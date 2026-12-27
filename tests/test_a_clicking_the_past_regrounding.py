from __future__ import annotations

"""Experiment A: Clicking the Past (arXiv:2612.33907v1) replay & regression suite.

Verifies on Koyori's canonical ObserverProfile -> UnifiedPerceptionSceneSource ->
Saved Blueprint v2 -> Compiler -> RuntimePlan -> Unique Runner ->
OutputDispatchFinalAdmission -> Receipt chain that:

1. Historical evidence may only confirm target *identity*, never stale coordinates.
2. List Reorder (A1):
   - A naive ActionTarget carrying historical Frame #1 coordinates is rejected
     fail-closed at the exact issue boundary (0 stale clicks on the wrong item).
   - Two-step identity re-grounding via ObserverProfile -> SceneState on Frame #2
     re-locates the target at its new slot even when another item now occupies
     Row 1 (navigation.target_id), clicking the exact new position with 0 stale clicks.
3. Disappeared Toast / Prompt (A2):
   - Pre-issue admission rejects a stale Frame #1 target when Frame #2 shows
     authoritative absence (0 clicks).
   - Current-frame ObserverProfile -> SceneState fails closed cleanly on Frame #2
     even with TemporalSceneStateTracker active (0 clicks).
4. Window Generation Drift (A3):
   - Final coordinates must remain bound to the exact same window generation;
     changing window_generation rejects before dispatch (0 clicks).
"""

from pathlib import Path
import time
from typing import Any

from PIL import Image

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.output_dispatch_final_admission import (
    evaluate_output_dispatch_final_admission,
    inspect_scene_target_evidence,
    scene_target_final_admission_policy,
)
from automation_studio.runtime_plan.capture_contract import (
    FrameSnapshot as HeadlessFrameSnapshot,
)
from automation_studio.temporal_scene_state import (
    TemporalSceneStateProfile,
    TemporalSceneStateTracker,
)
from automation_studio.unified_perception import (
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)


def _patch_pattern(kind: str, size: int = 24) -> Image.Image:
    """Create distinct high-contrast RGB patches that cannot cross-match."""
    img = Image.new("RGB", (size, size), (18, 22, 30))
    px = img.load()
    for y in range(size):
        for x in range(size):
            if kind == "alpha":
                # Cyan diagonal cross + bright top-left quadrant
                if x < size // 2 and y < size // 2:
                    px[x, y] = (30, 220, 240)
                elif abs(x - y) <= 2:
                    px[x, y] = (240, 240, 40)
            elif kind == "beta":
                # Magenta horizontal stripes + bright bottom-right quadrant
                if x >= size // 2 and y >= size // 2:
                    px[x, y] = (240, 50, 190)
                elif (y // 4) % 2 == 0:
                    px[x, y] = (250, 140, 40)
            elif kind == "toast":
                # Emerald border + bright white inner square
                if 2 <= x < size - 2 and 2 <= y < size - 2:
                    if 7 <= x < size - 7 and 7 <= y < size - 7:
                        px[x, y] = (245, 245, 245)
                    else:
                        px[x, y] = (40, 225, 110)
    return img


def _render_canvas(
    placements: dict[str, tuple[int, int]],
    patches: dict[str, Image.Image],
    *,
    width: int = 400,
    height: int = 300,
) -> bytes:
    """Render a deterministic RGB canvas placing patch centers at exact coordinates."""
    canvas = Image.new("RGB", (width, height), (20, 24, 34))
    for name, (cx, cy) in placements.items():
        patch = patches[name]
        w, h = patch.size
        canvas.paste(patch, (int(cx) - w // 2, int(cy) - h // 2))
    return canvas.tobytes()


def _make_scene_source(
    *,
    observers: list[dict[str, Any]],
    frames: list[tuple[bytes, int]],
    clock: list[float],
    temporal_enabled: bool = True,
    association_distance_px: float = 200.0,
) -> tuple[CaptureBackendV2Session, UnifiedPerceptionSceneSource]:
    index = {"i": 0}

    def provider(*, frame_id: int, region: Any = None) -> HeadlessFrameSnapshot:
        pos = min(index["i"], len(frames) - 1)
        payload, win_gen = frames[pos]
        index["i"] += 1
        clock[0] += 0.025
        return HeadlessFrameSnapshot(
            frame_id=int(frame_id),
            width=400,
            height=300,
            pixel_format="RGB",
            bytes_per_line=400 * 3,
            data=payload,
            coordinate_space="window_client",
            region=(0, 0, 400, 300),
            captured_at_monotonic=clock[0],
            source="clicking_the_past_replay",
            provider_id="injected_replay",
            metadata={
                "captured_at_monotonic": clock[0],
                "materialization_id": "mat.clicking_the_past.1",
                "source_generation": 1,
                "window_generation": int(win_gen),
                "backend_generation": 1,
                "device_generation": 1,
            },
        )

    profile = UnifiedPerceptionProfile.from_dict(
        {
            "source_id": "clicking_the_past_source",
            "coordinate_space": "window_client",
            "frame_max_age_ms": 2000,
            "event_ttl_ms": 2000,
            "observers": observers,
        }
    )
    temporal_profile = (
        TemporalSceneStateProfile.from_dict(
            {
                "enabled": True,
                "association_distance_px": float(association_distance_px),
                "entity_loss_tolerance_frames": {"confirm_toast": 2, "item_alpha": 2, "item_beta": 2},
            }
        )
        if temporal_enabled
        else None
    )
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=provider,
        run_id="clicking_the_past_run",
        backend_id="clicking_the_past_backend",
        temporal_scene_profile=temporal_profile,
        product_clock=lambda: clock[0],
    )
    assert source.capture_session is not None
    return source.capture_session, source


def _save_regrounding_blueprint(
    tmp_path: Path,
    *,
    filename: str,
    expected_target_id: str,
) -> Path:
    project = BlueprintV2Project(
        name=f"Clicking the Past - {expected_target_id}",
        entry_node="scene_source",
        nodes=[
            BlueprintV2Node(
                id="scene_source",
                spec="orchestrator.scene_state_source",
                title="Observe Current Scene",
                position=Position(0, 0),
                params={},
            ),
            BlueprintV2Node(
                id="reground_target",
                spec="target.from_scene_state",
                title="Re-ground Target By Identity",
                position=Position(260, 0),
                params={
                    "expected_target_id": expected_target_id,
                    "require_visible": True,
                    "require_fresh": True,
                    "require_exact_entity_evidence": True,
                    "max_issue_source_frame_age_ms": 500,
                },
            ),
            BlueprintV2Node(
                id="click_target",
                spec="input.click_target",
                title="Click Re-grounded Target",
                position=Position(520, 0),
                params={"button": "left"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e1", "exec", "scene_source", "success", "reground_target", "exec_in"),
            BlueprintV2Edge("e2", "data", "scene_source", "scene_state", "reground_target", "scene_state"),
            BlueprintV2Edge("e3", "exec", "reground_target", "success", "click_target", "exec_in"),
            BlueprintV2Edge("e4", "data", "reground_target", "target", "click_target", "target"),
        ],
        settings={"real_input": False, "dry_run": True},
    )
    path = tmp_path / filename
    save_blueprint_v2(project, path)
    return path


def _template_observer(observer_id: str, entity_id: str, template_path: Path) -> dict[str, Any]:
    return {
        "observer_id": observer_id,
        "observer_type": "rgb_patch_template",
        "params": {
            "template_path": str(template_path),
            "minimum_similarity": 0.90,
        },
        "output": {
            "kind": "entity_position",
            "entity_role": "target",
            "entity_id": entity_id,
        },
    }


def test_a1_list_reorder_blocks_stale_history_click_and_regrounds_to_new_slot(tmp_path: Path) -> None:
    """List reorder: Frame #1 has alpha at Row 1 (120, 80), beta at Row 2 (120, 200).
    Frame #2 swaps them: beta is now at Row 1 (120, 80), alpha moves to Row 2 (120, 200).
    """
    patches = {"alpha": _patch_pattern("alpha"), "beta": _patch_pattern("beta")}
    alpha_path = tmp_path / "alpha.png"
    beta_path = tmp_path / "beta.png"
    patches["alpha"].save(alpha_path)
    patches["beta"].save(beta_path)

    row1_xy = (120, 80)
    row2_xy = (120, 200)
    frame1_rgb = _render_canvas({"alpha": row1_xy, "beta": row2_xy}, patches)
    frame2_rgb = _render_canvas({"beta": row1_xy, "alpha": row2_xy}, patches)

    clock = [time.monotonic()]
    observers = [
        # Put beta first so after reorder (or in tie-breaking) beta can occupy navigation.target_id.
        _template_observer("obs_beta", "item_beta", beta_path),
        _template_observer("obs_alpha", "item_alpha", alpha_path),
    ]
    session, source = _make_scene_source(
        observers=observers,
        frames=[(frame1_rgb, 1), (frame2_rgb, 1)],
        clock=clock,
    )
    try:
        # Step 1 (Historical observation on Frame #1): alpha is at Row 1 (120, 80).
        scene_hist = source.observe_scene_state()
        proof_hist = inspect_scene_target_evidence(
            scene_hist, now_ms=clock[0] * 1000.0, expected_target_id="item_alpha"
        )
        assert proof_hist["ok"] is True, proof_hist
        hist_pos = proof_hist["entity"]["position"]
        assert abs(hist_pos["x"] - row1_xy[0]) <= 1
        assert abs(hist_pos["y"] - row1_xy[1]) <= 1

        # Step 2 (Current observation on Frame #2): list reordered!
        scene_curr = source.observe_scene_state()
        assert str(scene_curr["frame_id"]) != str(scene_hist["frame_id"])

        # (A1a) Naive baseline: clicking historical Frame #1 coordinate when Frame #2 is live MUST fail closed.
        stale_policy = scene_target_final_admission_policy(scene_hist, proof_hist, max_age_ms=500)
        stale_target = {
            "schema_version": "action_target_v1",
            "ok": True,
            "x": hist_pos["x"],
            "y": hist_pos["y"],
            "coordinate_space": "window_client",
            "metadata": {
                "target_id": "item_alpha",
                "target_identity": proof_hist["entity"]["track_id"],
                "target_track_id": proof_hist["entity"]["track_id"],
                "source_frame_captured_at_monotonic": scene_hist["perception"]["frame_manifest"]["captured_at_monotonic"],
                "dispatch_final_admission": stale_policy,
            },
        }
        stale_admission = evaluate_output_dispatch_final_admission(
            {"action_target": stale_target},
            latest_scene_state=scene_curr,
            issue_boundary_monotonic=clock[0],
        )
        assert stale_admission.admitted is False
        assert stale_admission.outcome == "cancelled_before_issue"
        assert stale_admission.reason == "target_moved_beyond_revalidation_budget_at_issue"
        delta_px = stale_admission.diagnostics.get("target_position_delta_px")
        assert delta_px is not None
        assert float(delta_px) >= 115.0

        # (A1b) Clicking-the-Past canonical Saved Blueprint v2 -> Unique Runner:
        # Historical step passes ONLY target identity ("item_alpha"); current frame
        # re-grounds coordinates onto Row 2 (120, 200) even though beta is now in Row 1!
        blueprint_path = _save_regrounding_blueprint(
            tmp_path,
            filename="a1_list_reorder_reground.blueprint_v2.json",
            expected_target_id="item_alpha",
        )
        product = run_saved_blueprint_product(
            blueprint_path,
            registry=default_registry(),
            services=RuntimeServiceBundle(
                scene_state_provider=lambda **_kwargs: {
                    "ok": True,
                    "scene_state": scene_curr,
                    "detail": "a1_current_reordered_frame",
                },
                dry_run_input_requested=True,
            ),
            max_steps=16,
            skip_wait=True,
        )
        assert product.result.ok is True, product.result.error
        assert (
            product.compiled.plan.meta.get("product_path")
            == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
        )
        assert product.result.visited == ["scene_source", "reground_target", "click_target"]
        resolved_target = product.result.action_targets["reground_target"]
        assert abs(resolved_target["x"] - row2_xy[0]) <= 1
        assert abs(resolved_target["y"] - row2_xy[1]) <= 1
        # Zero stale clicks on historical Row 1 (where distractor item_beta now sits!)
        assert abs(resolved_target["y"] - row1_xy[1]) >= 100
        assert resolved_target["metadata"]["target_id"] == "item_alpha"
        assert resolved_target["metadata"]["frame_id"] == str(scene_curr["frame_id"])
        assert product.result.input_results["click_target"]["ok"] is True
    finally:
        session.stop()


def test_a2_toast_disappeared_blocks_stale_click_and_fails_closed_on_current_frame(tmp_path: Path) -> None:
    """Transient toast visible at (300, 140) on Frame #1 disappears completely on Frame #2.
    Both pre-issue revalidation and current-frame re-grounding (even with TemporalTracker)
    must emit ZERO clicks on the vanished toast coordinate.
    """
    patches = {"toast": _patch_pattern("toast")}
    toast_path = tmp_path / "toast.png"
    patches["toast"].save(toast_path)

    toast_xy = (300, 140)
    frame1_rgb = _render_canvas({"toast": toast_xy}, patches)
    frame2_rgb = _render_canvas({}, patches)  # Toast vanished!

    clock = [time.monotonic()]
    session, source = _make_scene_source(
        observers=[_template_observer("obs_toast", "confirm_toast", toast_path)],
        frames=[(frame1_rgb, 1), (frame2_rgb, 1)],
        clock=clock,
        temporal_enabled=True,
    )
    try:
        scene_hist = source.observe_scene_state()
        proof_hist = inspect_scene_target_evidence(
            scene_hist, now_ms=clock[0] * 1000.0, expected_target_id="confirm_toast"
        )
        assert proof_hist["ok"] is True, proof_hist
        hist_pos = proof_hist["entity"]["position"]
        assert abs(hist_pos["x"] - toast_xy[0]) <= 1
        assert abs(hist_pos["y"] - toast_xy[1]) <= 1

        # Frame #2: toast has disappeared.
        scene_curr = source.observe_scene_state()
        assert scene_curr["observations"]["obs_toast"]["matched"] is False
        assert scene_curr["observations"]["obs_toast"]["authoritative_absence"] is True

        # (A2a) Pre-issue guard catches disappearance when latest SceneState is Frame #2.
        stale_policy = scene_target_final_admission_policy(scene_hist, proof_hist, max_age_ms=500)
        stale_target = {
            "schema_version": "action_target_v1",
            "ok": True,
            "x": hist_pos["x"],
            "y": hist_pos["y"],
            "coordinate_space": "window_client",
            "metadata": {
                "target_id": "confirm_toast",
                "target_identity": proof_hist["entity"]["track_id"],
                "target_track_id": proof_hist["entity"]["track_id"],
                "source_frame_captured_at_monotonic": scene_hist["perception"]["frame_manifest"]["captured_at_monotonic"],
                "dispatch_final_admission": stale_policy,
            },
        }
        stale_admission = evaluate_output_dispatch_final_admission(
            {"action_target": stale_target},
            latest_scene_state=scene_curr,
            issue_boundary_monotonic=clock[0],
        )
        assert stale_admission.admitted is False
        assert stale_admission.outcome == "cancelled_before_issue"
        assert stale_admission.reason == "target_invalidated_by_newer_scene_at_issue"

        # (A2b) Current-frame canonical Saved Blueprint v2 MUST fail closed with ZERO clicks!
        blueprint_path = _save_regrounding_blueprint(
            tmp_path,
            filename="a2_vanished_toast.blueprint_v2.json",
            expected_target_id="confirm_toast",
        )
        product = run_saved_blueprint_product(
            blueprint_path,
            registry=default_registry(),
            services=RuntimeServiceBundle(
                scene_state_provider=lambda **_kwargs: {
                    "ok": True,
                    "scene_state": scene_curr,
                    "detail": "a2_toast_vanished",
                },
                dry_run_input_requested=True,
            ),
            max_steps=16,
            skip_wait=True,
        )
        target_out = product.result.data_outputs["reground_target"]
        assert target_out["target"] is None
        assert target_out["visible"] is False
        assert target_out["entity_evidence_admission"]["ok"] is False
        assert "click_target" not in product.result.input_results
    finally:
        session.stop()


def test_a3_window_generation_change_blocks_click_even_at_identical_coordinates(tmp_path: Path) -> None:
    """Final coordinates must bind to the exact same window generation; identical pixels
    on a different window generation are rejected fail-closed before issue.
    """
    patches = {"alpha": _patch_pattern("alpha")}
    alpha_path = tmp_path / "alpha_win.png"
    patches["alpha"].save(alpha_path)

    xy = (160, 120)
    rgb = _render_canvas({"alpha": xy}, patches)
    clock = [3000.0]
    session, source = _make_scene_source(
        observers=[_template_observer("obs_alpha", "item_alpha", alpha_path)],
        frames=[(rgb, 1), (rgb, 2)],  # Same pixels, window_generation changed 1 -> 2!
        clock=clock,
    )
    try:
        scene_win1 = source.observe_scene_state()
        proof_win1 = inspect_scene_target_evidence(
            scene_win1, now_ms=clock[0] * 1000.0, expected_target_id="item_alpha"
        )
        assert proof_win1["ok"] is True

        scene_win2 = source.observe_scene_state()
        assert scene_win1["perception"]["frame_manifest"]["window_generation"] == 1
        assert scene_win2["perception"]["frame_manifest"]["window_generation"] == 2

        policy = scene_target_final_admission_policy(scene_win1, proof_win1, max_age_ms=500)
        target = {
            "schema_version": "action_target_v1",
            "ok": True,
            "x": proof_win1["entity"]["position"]["x"],
            "y": proof_win1["entity"]["position"]["y"],
            "coordinate_space": "window_client",
            "metadata": {
                "target_id": "item_alpha",
                "target_identity": proof_win1["entity"]["track_id"],
                "target_track_id": proof_win1["entity"]["track_id"],
                "source_frame_captured_at_monotonic": scene_win1["perception"]["frame_manifest"]["captured_at_monotonic"],
                "dispatch_final_admission": policy,
            },
        }
        admission = evaluate_output_dispatch_final_admission(
            {"action_target": target},
            latest_scene_state=scene_win2,
            issue_boundary_monotonic=clock[0],
        )
        assert admission.admitted is False
        assert admission.outcome == "cancelled_before_issue"
        assert admission.reason == "scene_generation_changed_at_issue"
    finally:
        session.stop()
