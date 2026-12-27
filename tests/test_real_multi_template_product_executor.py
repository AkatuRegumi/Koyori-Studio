from __future__ import annotations

from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

from automation_studio.blueprint_runtime_product import (
    CompiledBlueprintProduct,
    RuntimeServiceBundle,
    _materialize_live_template_probe_executor,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    normalize_multitemplate_priority_to_binding_options,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_template_adapter import (
    build_headless_template_probe_request,
)
from automation_studio.runtime_plan.headless_template_probe import (
    match_multi_template_on_headless_frame,
)
from automation_studio.runtime_plan.headless_template_runtime import (
    build_gated_headless_template_probe_executor,
)
from automation_studio.runtime_plan.models import (
    RuntimeInputBinding,
    RuntimeNode,
    RuntimePlan,
    RuntimeResource,
)
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.services.input_service import InputService
from automation_studio.ui_qt.resource_types import default_resource_value
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)


def _pattern(seed: int, *, width: int = 15, height: int = 13):
    rng = np.random.default_rng(seed)
    return rng.integers(30, 235, size=(height, width, 3), dtype=np.uint8)


def _write(path: Path, image) -> str:
    assert cv2.imwrite(str(path), image)
    return str(path.resolve())


def _frame(
    *,
    patch_a,
    patch_b,
    include_a: bool,
    include_b: bool,
    degrade_a: bool = False,
    frame_id: int = 1,
) -> FrameSnapshot:
    rng = np.random.default_rng(991 + frame_id)
    bgr = rng.integers(0, 28, size=(72, 112, 3), dtype=np.uint8)
    if include_a:
        rendered = patch_a.copy()
        if degrade_a:
            noise = np.random.default_rng(400 + frame_id).normal(
                0.0, 18.0, size=rendered.shape
            )
            rendered = np.clip(
                rendered.astype(np.float32) + noise, 0, 255
            ).astype(np.uint8)
        h, w = rendered.shape[:2]
        bgr[11 : 11 + h, 9 : 9 + w] = rendered
    if include_b:
        h, w = patch_b.shape[:2]
        bgr[36 : 36 + h, 67 : 67 + w] = patch_b
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    return FrameSnapshot(
        width=112,
        height=72,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=112 * 4,
        frame_id=frame_id,
        source="synthetic_real_image_multi_template_test",
        provider_id="screen_mss_headless",
        coordinate_space="screen",
        region=(0, 0, 112, 72),
        metadata={"synthetic_test": True, "source_generation": frame_id},
    )


def _candidates(
    path_a: str,
    path_b: str,
    *,
    priority_a: int = 10,
    priority_b: int = 20,
):
    return [
        {
            "name": "A",
            "path": path_a,
            "enabled": True,
            "priority": priority_a,
            "threshold": 0.55,
        },
        {
            "name": "B",
            "path": path_b,
            "enabled": True,
            "priority": priority_b,
            "threshold": 0.55,
        },
    ]


def test_real_multi_template_a_hit_b_miss_and_b_hit_a_miss(tmp_path):
    patch_a = _pattern(1)
    patch_b = _pattern(2)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)

    a_only = match_multi_template_on_headless_frame(
        frame=_frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=True,
            include_b=False,
        ),
        candidates=_candidates(path_a, path_b),
        selection_mode="priority_then_score",
        node_id="multi",
    )
    assert a_only.ok is True
    assert a_only.matched is True
    assert a_only.recognition_result["matched_template"] == "A"
    assert a_only.recognition_result["candidates"][0]["matched"] is True
    assert a_only.recognition_result["candidates"][1]["matched"] is False

    b_only = match_multi_template_on_headless_frame(
        frame=_frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=False,
            include_b=True,
            frame_id=2,
        ),
        candidates=_candidates(path_a, path_b),
        selection_mode="priority_then_score",
        node_id="multi",
    )
    assert b_only.matched is True
    assert b_only.recognition_result["matched_template"] == "B"


def test_real_multi_template_selection_modes_and_all_miss(tmp_path):
    patch_a = _pattern(11)
    patch_b = _pattern(12)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    frame = _frame(
        patch_a=patch_a,
        patch_b=patch_b,
        include_a=True,
        include_b=True,
        degrade_a=True,
        frame_id=4,
    )

    best = match_multi_template_on_headless_frame(
        frame=frame,
        candidates=_candidates(path_a, path_b, priority_a=100, priority_b=10),
        selection_mode="best_score",
        node_id="multi",
    )
    assert best.matched is True
    assert best.recognition_result["matched_template"] == "B"

    priority = match_multi_template_on_headless_frame(
        frame=frame,
        candidates=_candidates(path_a, path_b, priority_a=100, priority_b=10),
        selection_mode="priority_then_score",
        node_id="multi",
    )
    assert priority.matched is True
    assert priority.recognition_result["matched_template"] == "A"

    first = match_multi_template_on_headless_frame(
        frame=frame,
        candidates=_candidates(path_a, path_b, priority_a=1, priority_b=999),
        selection_mode="first_hit",
        node_id="multi",
    )
    assert first.recognition_result["matched_template"] == "A"

    miss = match_multi_template_on_headless_frame(
        frame=_frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=False,
            include_b=False,
            frame_id=5,
        ),
        candidates=[
            {**item, "threshold": 0.90}
            for item in _candidates(path_a, path_b)
        ],
        selection_mode="best_score",
        node_id="multi",
    )
    assert miss.ok is True
    assert miss.matched is False
    assert miss.recognition_result["matched_template"] == ""


def _resource_plan(
    path_a: str,
    path_b: str,
    *,
    op: str,
    timeout: float = 0.0,
    interval: float = 0.0,
):
    node = RuntimeNode(
        id="multi",
        op=op,
        params={
            "selection_mode": "priority_then_score",
            "threshold": 0.55,
            "coordinate_space": "screen",
            "timeout": timeout,
            "interval": interval,
        },
        input_bindings={
            "templates": [
                RuntimeInputBinding(
                    port="templates",
                    source_node="template_a",
                    source_port="template",
                    source_type="template_image",
                    resource_id="template_a",
                    edge_id="r_a",
                ),
                RuntimeInputBinding(
                    port="templates",
                    source_node="template_b",
                    source_port="template",
                    source_type="template_image",
                    resource_id="template_b",
                    edge_id="r_b",
                ),
            ]
        },
    )
    plan = RuntimePlan(
        project_name="real_multi_template_executor",
        entry_node="multi",
        nodes=[node],
        resources=[
            RuntimeResource(
                id="template_a",
                resource_type="template_image",
                value={
                    "path": path_a,
                    "threshold": 0.55,
                    "priority": 10,
                    "enabled": True,
                    "__resource_name": "A",
                },
            ),
            RuntimeResource(
                id="template_b",
                resource_type="template_image",
                value={
                    "path": path_b,
                    "threshold": 0.55,
                    "priority": 20,
                    "enabled": True,
                    "__resource_name": "B",
                },
            ),
        ],
    )
    return plan, node


def test_multiple_template_resource_bindings_reach_one_real_executor_attempt(tmp_path):
    patch_a = _pattern(21)
    patch_b = _pattern(22)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    plan, node = _resource_plan(path_a, path_b, op="multi_template_match")

    candidate = build_headless_template_probe_request(
        plan, node, project_root=tmp_path
    )
    assert candidate["request_ready"] is True
    request = candidate["request"]
    assert len(request["template_candidates"]) == 2
    assert [item["resource_id"] for item in request["template_candidates"]] == [
        "template_a",
        "template_b",
    ]

    frame = _frame(
        patch_a=patch_a,
        patch_b=patch_b,
        include_a=False,
        include_b=True,
        frame_id=6,
    )
    executor = build_gated_headless_template_probe_executor(
        plan,
        project_root=tmp_path,
        require_real_capture=False,
        allow_synthetic_fallback=False,
        frame_provider=lambda _request: frame,
    )
    result = executor(node, plan)
    assert result.ok is True
    assert result.matched is True
    assert result.recognition_result["matched_template"] == "B"
    assert result.recognition_result["evidence_origin"] == "synthetic"
    assert len(result.recognition_result["candidates"]) == 2


def test_wait_multi_template_polls_fresh_frames_until_real_match(tmp_path):
    patch_a = _pattern(31)
    patch_b = _pattern(32)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    plan, node = _resource_plan(
        path_a,
        path_b,
        op="wait_multi_template_match",
        timeout=0.02,
        interval=0.01,
    )
    frames = [
        _frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=False,
            include_b=False,
            frame_id=7,
        ),
        _frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=False,
            include_b=False,
            frame_id=8,
        ),
        _frame(
            patch_a=patch_a,
            patch_b=patch_b,
            include_a=True,
            include_b=False,
            frame_id=9,
        ),
    ]
    attempts: list[int] = []

    def frame_provider(request):
        attempt = int(request.get("attempt_index", 1) or 1)
        attempts.append(attempt)
        return frames[min(attempt - 1, len(frames) - 1)]

    executor = build_gated_headless_template_probe_executor(
        plan,
        project_root=tmp_path,
        require_real_capture=False,
        allow_synthetic_fallback=False,
        frame_provider=frame_provider,
    )
    result = executor(node, plan)
    assert result.ok is True
    assert result.matched is True
    recognition = result.recognition_result
    assert recognition["matched_template"] == "A"
    assert recognition["wait_attempts"] == 3
    assert recognition["wait_matched_at"] == 3
    assert recognition["wait_timeout"] is False
    assert recognition["headless_wait_multi_template_polling_v0_1"] is True
    assert attempts == [1, 2, 3]


def test_real_input_rejects_mock_or_synthetic_recognition_evidence():
    policy = SupervisedDesktopIOPolicy(
        policy_id="policy:test-real-evidence",
        mode=SUPERVISED_DESKTOP_REAL_MODE,
        capture_scope="virtual_desktop",
        allowed_actions=("mouse_click",),
        allowed_coordinate_spaces=("screen",),
        max_actions=2,
        max_total_duration_ms=5000,
        max_actions_per_second=10,
        max_action_burst=2,
        max_target_age_ms=1500,
        require_fresh_action_target=True,
    )
    runtime = SupervisedDesktopInputRuntime(
        resource_id="policy",
        policy=policy,
        authorization=None,
        run_id="run:test",
        real_input=True,
        input_service=InputService(),
        backend_id="dry_run",
        output_transport=OutputTransportResource(
            transport_id="output.test-real-evidence",
            backend_id="dry_run",
            fallback_policy="none",
            settings={},
        ).to_compiled_dict(),
        owner="test-owner",
        now_ms=lambda: 1000,
    )
    for origin in ("mock", "synthetic"):
        assert runtime._target_evidence_reason(
            "mouse_click",
            {
                "action_target": {
                    "metadata": {
                        "recognition": {
                            "matched": True,
                            "evidence_origin": origin,
                            "metadata": {},
                        }
                    }
                }
            },
        ) == "REAL_INPUT_REQUIRES_REAL_PERCEPTION_EVIDENCE"

    assert runtime._target_evidence_reason(
        "mouse_click",
        {
            "action_target": {
                "metadata": {
                    "recognition": {
                        "matched": True,
                        "evidence_origin": "real_capture",
                        "metadata": {},
                    }
                }
            }
        },
    ) == ""


def test_readonly_live_perception_mode_keeps_input_dry_and_requests_real_perception(tmp_path):
    request = CanonicalApplicationRunRequest(
        project_path=tmp_path / "readonly-live-perception.blueprint_v2.json",
        max_steps=5,
        execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    )
    product_request = CanonicalApplicationRunService._product_request(request)
    assert product_request.execution_settings["real_input"] is False
    assert product_request.execution_settings["dry_run"] is True
    assert product_request.execution_settings["real_perception"] is True


def test_readonly_live_perception_materializes_real_multi_template_executor(tmp_path, monkeypatch):
    patch_a = _pattern(41)
    patch_b = _pattern(42)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    plan, _node = _resource_plan(path_a, path_b, op="wait_multi_template_match")
    plan.settings = {
        "real_input": False,
        "dry_run": True,
        "real_perception": True,
    }
    source_path = tmp_path / "readonly-live-perception.blueprint_v2.json"
    source_path.write_text("{}\n", encoding="utf-8")
    compiled = CompiledBlueprintProduct(
        source_path=source_path,
        project=object(),
        plan=plan,
    )

    from automation_studio.runtime_plan import headless_screen_capture

    monkeypatch.setattr(
        headless_screen_capture.ScreenMssHeadlessCaptureProvider,
        "is_available",
        lambda self: True,
    )
    services, diagnostics = _materialize_live_template_probe_executor(
        compiled,
        RuntimeServiceBundle(),
    )
    assert services.probe_executor is not None
    assert diagnostics["materialized"] is True
    assert diagnostics["provider_id"] == "screen_mss_headless"
    assert diagnostics["mock_fallback"] is False
    assert diagnostics["real_input_requested"] is False
    assert diagnostics["real_perception_requested"] is True


def test_plain_dry_run_preserves_explicit_mock_semantics(tmp_path):
    patch_a = _pattern(51)
    patch_b = _pattern(52)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    plan, _node = _resource_plan(path_a, path_b, op="wait_multi_template_match")
    plan.settings = {"real_input": False, "dry_run": True}
    source_path = tmp_path / "plain-dry-run.blueprint_v2.json"
    source_path.write_text("{}\n", encoding="utf-8")
    original_services = RuntimeServiceBundle()
    services, diagnostics = _materialize_live_template_probe_executor(
        CompiledBlueprintProduct(
            source_path=source_path,
            project=object(),
            plan=plan,
        ),
        original_services,
    )
    assert services is original_services
    assert diagnostics == {}


def test_shared_template_resource_does_not_own_multitemplate_priority() -> None:
    value = default_resource_value("template_image")
    assert "priority" not in value


def test_unset_multitemplate_priority_is_neutral_not_connection_order(tmp_path: Path) -> None:
    patch_a = _pattern(61)
    patch_b = _pattern(62)
    path_a = _write(tmp_path / "a.png", patch_a)
    path_b = _write(tmp_path / "b.png", patch_b)
    plan, node = _resource_plan(path_a, path_b, op="multi_template_match")
    for resource in plan.resources:
        resource.value.pop("priority", None)

    candidate = build_headless_template_probe_request(
        plan, node, project_root=tmp_path
    )
    request = candidate["request"]
    assert [item["priority"] for item in request["template_candidates"]] == [0, 0]

    frame = _frame(
        patch_a=patch_a,
        patch_b=patch_b,
        include_a=True,
        include_b=True,
        degrade_a=True,
        frame_id=63,
    )
    result = match_multi_template_on_headless_frame(
        frame=frame,
        candidates=[
            {key: value for key, value in item.items() if key != "priority"}
            for item in request["template_candidates"]
        ],
        selection_mode="priority_then_score",
        node_id="multi",
    )
    assert result.matched is True
    assert [item["priority"] for item in result.recognition_result["candidates"]] == [0, 0]
    # With equal/neutral priority the score is the next discriminator.
    assert result.recognition_result["matched_template"] == "B"


def test_multitemplate_priority_is_authored_on_the_binding_not_resource_or_reference() -> None:
    details_source = Path("automation_studio/ui_qt/panels/details_panel.py").read_text(encoding="utf-8")
    assert "_resource_priority_edit" not in details_source
    assert 'form.addRow("多模板优先级"' not in details_source
    assert '"此订阅优先级"' in details_source
    assert "edge_update_requested" in details_source
    template_spec = default_registry().get("resource.template_image")
    assert all(param.name != "priority" for param in template_spec.params)

    edge = BlueprintV2Edge(
        id="edge_priority_roundtrip",
        kind="resource",
        src_node="template_ref",
        src_port="template",
        dst_node="multi",
        dst_port="templates",
        binding_options={"priority": 77},
    )
    restored = BlueprintV2Edge.from_dict(edge.to_dict())
    assert restored.binding_options == {"priority": 77}


def test_same_reference_can_have_different_priorities_for_two_multitemplate_consumers() -> None:
    shared = BlueprintV2Resource(
        id="shared_template",
        resource_type="template_image",
        name="共享模板",
        value={"path": "shared.png", "threshold": 0.85},
    )
    reference = BlueprintV2Node(
        id="shared_ref",
        spec="resource.template_image",
        title="共享模板引用",
        params={"resource_id": "shared_template"},
    )
    multi_a = BlueprintV2Node(
        id="multi_a",
        spec="vision.multi_template_match",
        title="多模板 A",
        params={"selection_mode": "priority_then_score"},
    )
    multi_b = BlueprintV2Node(
        id="multi_b",
        spec="vision.multi_template_match",
        title="多模板 B",
        params={"selection_mode": "priority_then_score"},
    )
    project = BlueprintV2Project(
        name="binding-scoped-priority",
        entry_node="multi_a",
        nodes=[reference, multi_a, multi_b],
        edges=[
            BlueprintV2Edge(
                id="e_a",
                kind="resource",
                src_node="shared_ref",
                src_port="template",
                dst_node="multi_a",
                dst_port="templates",
                binding_options={"priority": 100},
            ),
            BlueprintV2Edge(
                id="e_b",
                kind="resource",
                src_node="shared_ref",
                src_port="template",
                dst_node="multi_b",
                dst_port="templates",
                binding_options={"priority": 10},
            ),
        ],
        resources=[shared],
    )

    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    resources = plan.resource_map()
    assert "priority" not in resources["shared_template"].value
    assert "priority" not in resources["shared_ref"].value
    assert resources["shared_ref"].value["__resource_id"] == "shared_template"

    binding_a = plan.node_map()["multi_a"].input_bindings["templates"][0]
    binding_b = plan.node_map()["multi_b"].input_bindings["templates"][0]
    assert binding_a.resource_id == "shared_ref"
    assert binding_b.resource_id == "shared_ref"
    assert binding_a.options == {"priority": 100}
    assert binding_b.options == {"priority": 10}

    request_a = build_headless_template_probe_request(plan, plan.node_map()["multi_a"])
    request_b = build_headless_template_probe_request(plan, plan.node_map()["multi_b"])
    assert request_a["template_candidates"][0]["priority"] == 100
    assert request_b["template_candidates"][0]["priority"] == 10



def test_legacy_reference_priority_migrates_once_to_outgoing_template_bindings() -> None:
    reference = BlueprintV2Node(
        id="legacy_ref",
        spec="resource.template_image",
        title="旧引用",
        params={"resource_id": "shared_template", "priority": 37},
    )
    multi_a = BlueprintV2Node(
        id="multi_a",
        spec="vision.multi_template_match",
        title="A",
        params={"selection_mode": "priority_then_score"},
    )
    multi_b = BlueprintV2Node(
        id="multi_b",
        spec="vision.multi_template_match",
        title="B",
        params={"selection_mode": "priority_then_score"},
    )
    project = BlueprintV2Project(
        name="legacy-reference-priority-migration",
        entry_node="multi_a",
        nodes=[reference, multi_a, multi_b],
        edges=[
            BlueprintV2Edge(
                id="e_a",
                kind="resource",
                src_node="legacy_ref",
                src_port="template",
                dst_node="multi_a",
                dst_port="templates",
            ),
            BlueprintV2Edge(
                id="e_b",
                kind="resource",
                src_node="legacy_ref",
                src_port="template",
                dst_node="multi_b",
                dst_port="templates",
                binding_options={"priority": 9},
            ),
        ],
        resources=[
            BlueprintV2Resource(
                id="shared_template",
                resource_type="template_image",
                value={"path": "shared.png", "threshold": 0.85},
            )
        ],
    )

    changed = normalize_multitemplate_priority_to_binding_options(project)
    assert changed == 2
    assert "priority" not in reference.params
    assert project.edges[0].binding_options == {"priority": 37}
    # Explicit per-binding authoring wins over the historical node value.
    assert project.edges[1].binding_options == {"priority": 9}

    # The migrated project is current-schema-valid and keeps one authority.
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    assert plan.node_map()["multi_a"].input_bindings["templates"][0].options == {"priority": 37}
    assert plan.node_map()["multi_b"].input_bindings["templates"][0].options == {"priority": 9}
