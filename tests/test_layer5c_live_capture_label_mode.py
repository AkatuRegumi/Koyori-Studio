from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from automation_studio.live_capture_label_mode import (
    LiveCaptureLabelError,
    LiveCaptureLabelSession,
    LiveCaptureState,
    live_capture_label_authority_facts,
)
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenHeadlessCaptureResult
from automation_studio.training_dataset_project import AnnotationProjectStore, SplitConfig


BLUEPRINT = Path(__file__).parents[1] / "examples" / "koyori_training_live_virtual_desktop_capture.blueprint_v2.json"


class FakeMssProvider:
    def __init__(self, width: int = 12, height: int = 8) -> None:
        self.width = width
        self.height = height
        self.calls = 0

    def capture_frame(self, *, region=None, frame_id: int = 1):
        assert region is None
        self.calls += 1
        data = bytearray(self.width * self.height * 4)
        for y in range(self.height):
            for x in range(self.width):
                offset = (y * self.width + x) * 4
                data[offset + 0] = (10 + x + self.calls) % 256  # B
                data[offset + 1] = (20 + y) % 256               # G
                data[offset + 2] = (30 + x + y) % 256           # R
                data[offset + 3] = 255
        frame = FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="bgra8",
            data=bytes(data),
            bytes_per_line=self.width * 4,
            frame_id=frame_id,
            timestamp=f"fake-{frame_id}",
            source="fake_mss",
            provider_id="screen_mss_headless",
            coordinate_space="screen",
            region=(0, 0, self.width, self.height),
            metadata={"backend_generation": 1},
        )
        return ScreenHeadlessCaptureResult(
            ok=True,
            captured=True,
            frame=frame,
            real_capture_available=True,
        )


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    AnnotationProjectStore(root).create(
        project_id="layer5c.test",
        display_name="Layer 5C Test",
        classes=["target", "danger"],
        split=SplitConfig(seed="layer5c"),
    )
    return root


def test_live_capture_uses_saved_blueprint_standard_compile_and_detaches_paused_keyframe(tmp_path: Path) -> None:
    project = _project(tmp_path)
    fake = FakeMssProvider()
    with LiveCaptureLabelSession(project, BLUEPRINT, mss_provider=fake) as session:
        assert session.compiled.plan.meta.get("runtime_plan_handbuilt") is False
        assert session.compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
        assert session.state is LiveCaptureState.READY
        assert session.runtime is None
        assert session.provider_id == ""
        assert fake.calls == 0
        with pytest.raises(LiveCaptureLabelError, match="LIVE_CAPTURE_NOT_STARTED"):
            session.capture_once()
        session.start()
        assert session.provider_id == "mss_virtual_desktop"
        frame = session.capture_once()
        assert frame.width == 12 and frame.height == 8
        assert len(frame.rgb) == 12 * 8 * 3
        assert session.state is LiveCaptureState.RUNNING
        session.pause()
        saved = session.save_paused_keyframe()
        assert saved.imported is True
        assert saved.source_kind == "live_capture_keyframe"
        loaded = session.store.load()
        persisted = next(item for item in loaded.frames if item.frame_id == saved.frame_id)
        provenance = dict(persisted.extras.get("capture_provenance", {}))
        assert provenance["provider_id"] == "mss_virtual_desktop"
        assert provenance["window_title_persisted"] is False
        assert provenance["window_hwnd_persisted"] is False
        assert provenance["framelease_persisted"] is False
        assert "hwnd" not in provenance
        assert "window_title" not in provenance
        # Re-saving an identical paused frame is content-deduplicated and does not create a second frame.
        duplicate = session.save_paused_keyframe()
        assert duplicate.imported is False
        assert len(session.store.load().frames) == 1


def test_paused_keyframe_becomes_normal_replay_annotation_project_frame(tmp_path: Path) -> None:
    project = _project(tmp_path)
    session = LiveCaptureLabelSession(project, BLUEPRINT, mss_provider=FakeMssProvider())
    try:
        session.start()
        session.capture_once()
        session.pause()
        saved = session.save_paused_keyframe()
        review = ReplayReviewSession(project)
        review.seek_frame(saved.frame_id)
        created = review.add_bbox(class_id=0, bbox={"x": 1, "y": 1, "width": 5, "height": 4})
        assert created.source == "manual_keyframe"
        assert review.current_view().annotations[0].annotation_id == created.annotation_id
        session.resume()
        assert session.capture_once().capture_index == 2
    finally:
        session.close()


def test_pause_requires_frame_and_capture_while_paused_fails_closed(tmp_path: Path) -> None:
    session = LiveCaptureLabelSession(_project(tmp_path), BLUEPRINT, mss_provider=FakeMssProvider())
    try:
        with pytest.raises(LiveCaptureLabelError, match="LIVE_CAPTURE_NOT_STARTED"):
            session.pause()
        session.start()
        with pytest.raises(LiveCaptureLabelError, match="LIVE_CAPTURE_PAUSE_REQUIRES_FRAME"):
            session.pause()
        session.capture_once()
        session.pause()
        with pytest.raises(LiveCaptureLabelError, match="LIVE_CAPTURE_SESSION_NOT_RUNNING"):
            session.capture_once()
    finally:
        session.close()


def test_live_preview_is_explicit_start_and_retains_only_latest_cpu_frame(tmp_path: Path) -> None:
    fake = FakeMssProvider(width=20, height=10)
    session = LiveCaptureLabelSession(_project(tmp_path), BLUEPRINT, mss_provider=fake)
    try:
        ready = session.snapshot()
        assert ready.state is LiveCaptureState.READY
        assert ready.retained_preview_frame_count == 0
        assert ready.retained_preview_payload_bytes == 0
        assert session.runtime is None
        assert fake.calls == 0

        session.start()
        for _ in range(40):
            session.capture_once()
        live = session.snapshot()
        assert live.capture_count == 40
        assert live.retained_preview_frame_count == 1
        assert live.retained_preview_payload_bytes == 20 * 10 * 3
        assert session.latest_frame is not None
        assert session.latest_frame.capture_index == 40
    finally:
        session.close()
    closed = session.snapshot()
    assert closed.state is LiveCaptureState.CLOSED
    assert closed.retained_preview_frame_count == 0
    assert closed.retained_preview_payload_bytes == 0


def test_real_input_capture_blueprint_is_rejected_before_capture_materialization(tmp_path: Path) -> None:
    project = _project(tmp_path)
    payload = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    payload["settings"]["real_input"] = True
    path = tmp_path / "unsafe.blueprint_v2.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    fake = FakeMssProvider()
    with pytest.raises(LiveCaptureLabelError, match="LIVE_CAPTURE_BLUEPRINT_REAL_INPUT_FORBIDDEN"):
        LiveCaptureLabelSession(project, path, mss_provider=fake)
    assert fake.calls == 0


def test_layer5c_authority_is_readonly_capture_only_no_runner_input_or_dispatch() -> None:
    facts = live_capture_label_authority_facts()
    assert facts == {
        "data_only": True,
        "saved_blueprint_standard_compile": True,
        "readonly_capture_session_authority": True,
        "automatic_capture_start": False,
        "runtime_plan_execution_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "live_dispatch_authority": False,
        "model_promotion_authority": False,
        "hidden_capture_fallback": False,
        "durable_live_capture_state": False,
    }

    source = (Path(__file__).parents[1] / "automation_studio" / "live_capture_label_mode.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)
    assert not any(name.startswith("automation_studio.services.input") for name in imported)
    assert "run_saved_blueprint_product" not in called_names
    assert "run_compiled_blueprint_product" not in called_names
    assert "run_minimal_runtime_plan" not in called_names


def test_qt_live_label_surface_exposes_t3_controls_and_uses_saved_keyframe_before_editing() -> None:
    source = (Path(__file__).parents[1] / "automation_studio" / "ui_qt" / "live_capture_label_mode.py").read_text(encoding="utf-8")
    for marker in (
        "LiveCaptureLabelWorkbenchWindow",
        "开始采集",
        "就绪——尚未开始采集",
        "暂停",
        "继续",
        "保存暂停关键帧",
        "绘制新标注框",
        "重画选中标注框",
        "标记关键帧为困难样本",
        "导出 YOLO",
        "LiveCaptureLabelSession",
        "ReplayReviewSession",
        "无 Runner / 无输入 / 无实时调度",
    ):
        assert marker in source


def test_qt_workbench_open_is_idle_until_explicit_start_action() -> None:
    source = (Path(__file__).parents[1] / "automation_studio" / "ui_qt" / "live_capture_label_mode.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    window_class = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "LiveCaptureLabelWorkbenchWindow"
    )
    init_fn = next(
        node for node in window_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "__init__"
    )
    init_started_calls = [
        node for node in ast.walk(init_fn)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "start"
    ]
    assert init_started_calls == []

    start_fn = next(
        node for node in window_class.body
        if isinstance(node, ast.FunctionDef) and node.name == "_start_capture"
    )
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "start"
        for node in ast.walk(start_fn)
    )


def test_default_training_live_capture_blueprint_is_explicit_no_input_no_fallback() -> None:
    payload = json.loads(BLUEPRINT.read_text(encoding="utf-8"))
    assert payload["schema"] == "blueprint_v2"
    assert payload["settings"]["real_input"] is False
    transports = [item for item in payload["resources"] if item.get("resource_type") == "capture_transport"]
    assert len(transports) == 1
    assert transports[0]["value"]["provider_id"] == "mss_virtual_desktop"
    assert transports[0]["value"]["fallback_policy"] == "none"
    assert payload["meta"]["training_workbench_runner_authority"] is False
    assert payload["meta"]["training_workbench_input_authority"] is False


def test_window_training_capture_authoring_saves_stable_binding_without_hwnd_and_compiles(tmp_path: Path) -> None:
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.training_capture_source_authoring import (
        TrainingWindowCaptureSelection,
        author_training_window_capture_blueprint,
    )

    output = tmp_path / "selected_window.blueprint_v2.json"
    selection = TrainingWindowCaptureSelection(
        title="Example Game",
        window_class="GameWindowClass",
        process_executable=r"C:\\Games\\example.exe",
    )
    result = author_training_window_capture_blueprint(selection, output)
    assert result.provider_id == "wgc_window"
    payload = json.loads(output.read_text(encoding="utf-8"))
    serialized = json.dumps(payload, ensure_ascii=False).casefold()
    assert '"hwnd"' not in serialized
    assert '"process_id"' not in serialized
    assert '"pid"' not in serialized

    resources = {item["resource_type"]: item for item in payload["resources"]}
    binding = resources["window_binding"]["value"]
    source = resources["capture_source"]["value"]
    transport = resources["capture_transport"]["value"]
    assert binding["title_match"] == {"mode": "exact", "value": "Example Game"}
    assert binding["ambiguity_policy"] == "fail_closed"
    assert source["source_kind"] == "window_client"
    assert source["coordinate_space"] == "window_client"
    assert transport["provider_id"] == "wgc_window"
    assert transport["fallback_policy"] == "none"

    compiled = compile_saved_blueprint_product(output)
    scene = next(node for node in compiled.plan.nodes if node.op == "scene_state_source")
    assert scene.params["compiled_capture_source"]["source_kind"] == "window_client"
    assert scene.params["compiled_capture_transport"]["provider_id"] == "wgc_window"
    assert scene.params["compiled_window_binding"]["title_match"]["value"] == "Example Game"
    assert compiled.plan.meta.get("runtime_plan_handbuilt") is False


def test_selected_window_wgc_capture_uses_formal_windowbinding_and_returns_window_client_rgb(tmp_path: Path) -> None:
    from automation_studio.io_transport_resources import CaptureProviderRegistry
    from automation_studio.services.window_service import RectInfo, WindowInfo
    from automation_studio.training_capture_source_authoring import (
        TrainingWindowCaptureSelection,
        author_training_window_capture_blueprint,
    )

    info = WindowInfo(
        hwnd=4242,
        title="Example Game",
        rect=RectInfo(20, 30, 660, 390),
        client_rect=RectInfo(20, 30, 660, 390),
        class_name="GameWindowClass",
        process_id=777,
        process_executable=r"C:\\Games\\example.exe",
    )

    class FakeWindowService:
        def list_windows(self, *, exclude_hwnds=None, include_noise=False):
            return [info]

        def capture_target_health(self, hwnd: int):
            assert hwnd == 4242
            return {"supported": True, "exists": True, "minimized": False, "client_width": 640, "client_height": 360}

        def window_info(self, hwnd: int):
            return info if hwnd == 4242 else None

        def is_window_minimized(self, hwnd: int) -> bool:
            return False

    class FakeWgcProvider:
        def __init__(self, *, title: str, hwnd: int) -> None:
            self.title = title
            self.hwnd = hwnd
            self.closed = False

        def capture_frame(self, *, frame_id: int, region=None) -> FrameSnapshot:
            assert region is None
            assert self.hwnd == 4242
            width, height = 16, 9
            return FrameSnapshot(
                width=width,
                height=height,
                pixel_format="RGB",
                data=bytes([11, 22, 33]) * (width * height),
                bytes_per_line=width * 3,
                frame_id=frame_id,
                timestamp=f"fake-wgc-{frame_id}",
                source="fake_wgc_window",
                provider_id="wgc_window",
                coordinate_space="window_client",
                region=(0, 0, width, height),
                metadata={"backend_generation": 1, "source_generation": 1},
            )

        def close(self, reason: str = "") -> None:
            self.closed = True

    def fake_wgc_factory(perception, *, window_title="", window_hwnd=None, window_service=None, windows_capture_module=None):
        assert window_title == "Example Game"
        assert int(window_hwnd or 0) == 4242
        return FakeWgcProvider(title=window_title, hwnd=int(window_hwnd or 0))

    blueprint = tmp_path / "window_capture.blueprint_v2.json"
    author_training_window_capture_blueprint(TrainingWindowCaptureSelection.from_window_info(info), blueprint)
    registry = CaptureProviderRegistry.default(wgc_provider_factory=fake_wgc_factory)
    session = LiveCaptureLabelSession(
        _project(tmp_path),
        blueprint,
        window_service=FakeWindowService(),
        capture_provider_registry=registry,
    )
    try:
        assert session.state is LiveCaptureState.READY
        session.start()
        assert session.provider_id == "wgc_window"
        preview = session.capture_once()
        assert preview.coordinate_space == "window_client"
        assert preview.provider_id == "wgc_window"
        assert preview.width == 16 and preview.height == 9
        assert session.snapshot().retained_preview_frame_count == 1
    finally:
        session.close()


def test_qt_live_label_surface_exposes_window_or_desktop_capture_source_selection() -> None:
    source = (Path(__file__).parents[1] / "automation_studio" / "ui_qt" / "live_capture_label_mode.py").read_text(encoding="utf-8")
    for marker in (
        "采集源：",
        "窗口客户区 — WGC（游戏推荐）",
        "虚拟桌面 — MSS",
        "选择窗口…",
        "WindowService",
        "TrainingWindowCaptureSelection",
        "author_training_window_capture_blueprint",
        "window_client | wgc_window",
        "virtual_desktop | mss_virtual_desktop",
    ):
        assert marker in source
    assert "native_wgc_gpu_surface" not in source
