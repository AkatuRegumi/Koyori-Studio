from __future__ import annotations

from pathlib import Path
import shutil

from automation_studio.atomic_input_product import (
    build_atomic_input_authorization_for_plan,
    materialize_atomic_input_product,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.deterministic_body_action_authoring import (
    DeterministicBodyActionAuthoringService,
)
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.gameplay_trial_workbench import project_gameplay_io_diagnostics
from automation_studio.input_ownership import InputOwnership
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.resident_local_control import (
    CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    CONTROL_GAMEPLAY_IO_CATALOG,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.services.input_service import InputResult, InputService


ROOT = Path(__file__).resolve().parents[1]


def _service(tmp_path: Path) -> GameplayIOProfileService:
    template_src = ROOT / "examples" / "koyori_primary_window_wgc_context.blueprint_v2.json"
    template_dst = tmp_path / "examples" / template_src.name
    template_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_src, template_dst)
    return GameplayIOProfileService(
        project_root=tmp_path,
        node_registry=default_registry(),
    )


def _body_action(tmp_path: Path, key: str = "a") -> dict:
    return DeterministicBodyActionAuthoringService(
        project_root=tmp_path,
        node_registry=default_registry(),
    ).author_key_press(
        display_name=f"Gameplay body {key.upper()}",
        key=key,
        duration_s=0.0,
        note="V4.497 explicit I/O test",
    )


def test_v497_catalog_projects_existing_capture_and_output_truth_without_auto_selection(
    tmp_path: Path,
) -> None:
    catalog = _service(tmp_path).catalog()
    capture = {
        item["provider_id"]: item
        for item in catalog["capture_providers"]
    }
    output = {
        item["backend_id"]: item
        for item in catalog["output_backends"]
    }

    assert "wgc_window" in capture
    assert capture["wgc_window"]["bound_window_compatible"] is True
    assert "bound_foreground_pyautogui" in output
    assert "targeted_win32_message" in output
    assert output["bound_foreground_pyautogui"]["body_key_test_compatible"] is True
    assert output["targeted_win32_message"]["body_key_test_compatible"] is True
    assert output["windows_ui_automation"]["body_key_test_compatible"] is False
    assert catalog["automatic_backend_selection"] is False
    assert catalog["silent_fallback"] is False
    assert catalog["dispatch_authority"] is False
    assert catalog["runner_authority"] is False


def test_v497_selected_capture_provider_authors_normal_compilable_observation_blueprint(
    tmp_path: Path,
) -> None:
    result = _service(tmp_path).author_observation_profile(provider_id="wgc_window")
    assert result["ok"] is True
    assert result["provider_id"] == "wgc_window"
    assert result["standard_validation_ok"] is True
    assert result["standard_compile_preview_ok"] is True
    assert result["capture_binding_count"] == 1
    assert result["capture_authority"] is False

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    transports = [
        item
        for item in project.resources
        if item.resource_type == "capture_transport"
    ]
    assert len(transports) == 1
    assert transports[0].value["provider_id"] == "wgc_window"
    assert transports[0].value["fallback_policy"] == "none"


def test_v497_selected_output_transport_is_explicit_saved_resource_and_compiles(
    tmp_path: Path,
) -> None:
    body = _body_action(tmp_path, "a")
    result = _service(tmp_path).author_output_test_variant(
        body_blueprint_path=body["blueprint_path"],
        backend_id="targeted_win32_message",
    )
    assert result["ok"] is True
    assert result["backend_id"] == "targeted_win32_message"
    assert result["standard_validation_ok"] is True
    assert result["standard_compile_preview_ok"] is True
    assert result["output_binding_count"] == 1
    assert result["automatic_backend_selection"] is False

    project = load_blueprint_v2(Path(result["blueprint_path"]))
    transports = [
        item
        for item in project.resources
        if item.resource_type == "output_transport"
    ]
    assert len(transports) == 1
    value = transports[0].value
    assert value["backend_id"] == "targeted_win32_message"
    assert value["fallback_policy"] == "none"
    assert value["settings"]["message_timeout_ms"] == 250

    edges = [
        item
        for item in project.edges
        if item.kind == "resource" and item.dst_port == "output_transport"
    ]
    assert len(edges) == 1
    assert edges[0].dst_node == "body_action"


class _WindowService:
    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


class _TargetedRecordingInputService:
    def __init__(self) -> None:
        self.requests = []
        self._truth = InputService()

    def backend_spec(self, backend_id: str):
        return self._truth.backend_spec(backend_id)

    def execute(self, request):
        self.requests.append(request)
        return InputResult(
            ok=True,
            action=request.action,
            backend=request.backend,
            target_mode=request.target_mode,
            coordinate_space=request.coordinate_space,
            key=request.key,
            hwnd=request.hwnd,
            window_title=request.window_title,
            dry_run=False,
            background=True,
            cursor_seized=False,
            requires_foreground=False,
            foreground_activated=False,
            safety_confirmed=True,
            real_input_enabled=True,
            metadata={
                **dict(request.metadata or {}),
                "output_dispatch_lifecycle": {
                    "phase": "COMPLETED",
                    "detail": "targeted Win32 message primitive completed",
                },
            },
        )


def _lease() -> ResolvedRuntimeWindowLease:
    return ResolvedRuntimeWindowLease(
        lease_id="window.lease:v497",
        profile_id="window.target:v497",
        profile_content_hash="sha256:v497",
        binding_generation=1,
        window_generation=1,
        resolved_at_ms=1000,
        resolved_hwnd=4242,
        process_id=9001,
        current_title="Gameplay Target",
        window_class="GameplayFixture",
        process_executable=r"C:\fixture\game.exe",
        client_rect={"left": 0, "top": 0, "right": 800, "bottom": 600},
        window_rect={"left": 0, "top": 0, "right": 800, "bottom": 600},
        dpi=96,
    )


def test_v497_atomic_compatibility_path_consumes_compiled_selected_output_transport(
    tmp_path: Path,
) -> None:
    body = _body_action(tmp_path, "a")
    variant = _service(tmp_path).author_output_test_variant(
        body_blueprint_path=body["blueprint_path"],
        backend_id="targeted_win32_message",
    )
    project = load_blueprint_v2(Path(variant["blueprint_path"]))
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    plan.settings["real_input"] = True
    plan.settings["dry_run"] = False

    node = plan.node_map()["body_action"]
    compiled = dict(node.params["compiled_output_transport"])
    assert compiled["backend_id"] == "targeted_win32_message"

    auth = build_atomic_input_authorization_for_plan(
        plan,
        run_id="run.v497.targeted",
        operator_confirmed=True,
        now_ms=1000,
        real_input_requested=True,
    )
    assert auth is not None

    lease = _lease()
    service = _TargetedRecordingInputService()
    exact_window_ownership = InputOwnership()
    runtime = materialize_atomic_input_product(
        plan,
        input_service=service,
        atomic_input_authorization=auth,
        input_window_service=_WindowService(),
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=lambda candidate: candidate.to_window_info(),
        now_ms=lambda: 1001,
        input_ownership_resolver=lambda backend_id, target, real: (
            exact_window_ownership
            if backend_id == "targeted_win32_message" and target == lease.profile_id and real
            else InputOwnership()
        ),
    )
    assert runtime is not None
    assert runtime.backend_id == "targeted_win32_message"
    assert runtime.output_transport_id.endswith("targeted_win32_message")
    assert runtime.requires_foreground is False
    assert runtime.background is True
    assert runtime.ownership is exact_window_ownership

    result = runtime.execute(node, plan)
    assert result.ok is True
    assert len(service.requests) == 1
    request = service.requests[0]
    assert request.backend == "targeted_win32_message"
    assert request.hwnd == lease.resolved_hwnd
    assert request.requires_foreground is False
    assert request.metadata["require_foreground_activation"] is False
    assert "require_exact_foreground_hwnd" not in request.metadata


def test_v497_runtime_diagnostics_separate_transport_success_from_game_effect() -> None:
    terminal = {
        "found": True,
        "run": {
            "run_id": "run.v497",
            "lifecycle_state": "SUCCEEDED",
            "terminal_reason": "canonical_product_run_completed",
            "result_summary": [["ok", True], ["run_state", "completed"]],
            "input_ownership_summary": {
                "details": [
                    [
                        "last_input_result",
                        [
                            ["ok", True],
                            ["action", "key_press"],
                            ["backend", "targeted_win32_message"],
                            ["key", "a"],
                            ["hwnd", 4242],
                            ["window_title", "DNF"],
                            ["requires_foreground", False],
                            ["foreground_activated", False],
                            [
                                "metadata",
                                [
                                    ["output_transport_id", "output_transport:gameplay_test:targeted_win32_message"],
                                    [
                                        "output_dispatch_lifecycle",
                                        [["phase", "COMPLETED"], ["detail", "message completed"]],
                                    ],
                                ],
                            ],
                        ],
                    ]
                ]
            },
        },
    }
    projected = project_gameplay_io_diagnostics(
        terminal,
        selected_capture_provider="wgc_window",
        selected_output_backend="targeted_win32_message",
    )
    assert projected["observation_input"]["selected_provider"] == "wgc_window"
    assert projected["output"]["selected_backend"] == "targeted_win32_message"
    assert projected["output"]["actual_backend"] == "targeted_win32_message"
    assert projected["output"]["dispatch_phase"] == "COMPLETED"
    assert projected["canonical_run"]["state"] == "SUCCEEDED"
    assert projected["game_effect"]["status"] == "UNKNOWN"


def test_v497_resident_typed_controls_project_catalog_and_author_normal_blueprints(
    tmp_path: Path,
) -> None:
    service = _service(tmp_path)
    body = _body_action(tmp_path, "s")
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        gameplay_io_profile_service=service,
    )

    catalog = server._dispatch(CONTROL_GAMEPLAY_IO_CATALOG, {})
    observation = server._dispatch(
        CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
        {"provider_id": "wgc_window"},
    )
    output = server._dispatch(
        CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
        {
            "body_blueprint_path": body["blueprint_path"],
            "backend_id": "targeted_win32_message",
        },
    )

    assert catalog["dispatch_authority"] is False
    assert observation["capture_authority"] is False
    assert output["input_authority"] is False
    assert Path(observation["blueprint_path"]).is_file()
    assert Path(output["blueprint_path"]).is_file()
    assert {
        CONTROL_GAMEPLAY_IO_CATALOG,
        CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
        CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    }.issubset(RESIDENT_LOCAL_CONTROL_OPERATIONS)
    assert CONTROL_GAMEPLAY_IO_CATALOG in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


class _RecordingShell(KoyoriDesktopShellController):
    def __init__(self, project_root: Path) -> None:
        super().__init__(project_root=project_root, state_dir=project_root / "state")
        self.calls: list[tuple[str, dict]] = []

    def _request_result(self, operation, payload=None, *, timeout_s=None):  # type: ignore[override]
        self.calls.append((str(operation), dict(payload or {})))
        return {"ok": True}


def test_v497_shell_facade_is_typed_and_never_selects_backend_implicitly(
    tmp_path: Path,
) -> None:
    shell = _RecordingShell(tmp_path)
    shell.gameplay_io_catalog()
    shell.author_gameplay_observation_profile(provider_id="wgc_window")
    shell.author_gameplay_output_test_variant(
        body_blueprint_path=tmp_path / "body.blueprint_v2.json",
        backend_id="targeted_win32_message",
    )

    assert [item[0] for item in shell.calls] == [
        CONTROL_GAMEPLAY_IO_CATALOG,
        CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
        CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    ]
    assert shell.calls[1][1] == {"provider_id": "wgc_window"}
    assert shell.calls[2][1]["backend_id"] == "targeted_win32_message"


def test_v497_does_not_create_second_runner_or_game_specific_io_runtime() -> None:
    forbidden = (
        ROOT / "automation_studio" / "gameplay_io_runner.py",
        ROOT / "automation_studio" / "gameplay_io_runtime.py",
        ROOT / "automation_studio" / "dnf_input_backend.py",
        ROOT / "automation_studio" / "dnf_capture_backend.py",
    )
    assert all(not item.exists() for item in forbidden)
