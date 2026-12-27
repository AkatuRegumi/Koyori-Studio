from __future__ import annotations

import argparse

from .command_registry import ArgumentSpec, RegisteredCommand
from .command_spec import CommandCategory, CommandSpec, RegistrationMode

_OWNER = "automation_studio.cli.diagnostic_reporting_commands"


def cmd_window_foreground_probe(args: argparse.Namespace) -> int:
    from automation_studio.guarded_game_pilot_windows_host import (
        probe_foreground_window,
        render_window_foreground_probe,
        write_window_foreground_probe,
    )

    try:
        result = probe_foreground_window(
            countdown_seconds=int(args.countdown_seconds),
            binding_generation=max(1, int(args.binding_generation)),
        )
        json_path, text_path = write_window_foreground_probe(result, args.output_dir)
        if bool(args.print):
            print(render_window_foreground_probe(result), end="")
        if bool(args.check) and not bool(result.get("ok", False)):
            print(f"[ERROR] foreground window probe failed: {result.get('terminal_reason', '')}")
            print(f"[INFO] report: {json_path} / {text_path}")
            return 1
        if bool(result.get("ok", False)):
            window = result.get("window") if isinstance(result.get("window"), dict) else {}
            print(
                "[OK] foreground window probe ready: "
                f"hwnd={window.get('hwnd_hex', window.get('hwnd'))} "
                f"title={window.get('title', '')!r} "
                f"client={((window.get('client_rect_screen') or {}).get('width', 0))}x{((window.get('client_rect_screen') or {}).get('height', 0))}"
            )
        else:
            print(f"[WARN] foreground window probe not ready: {result.get('terminal_reason', '')}")
        print(f"[OK] report: {json_path} / {text_path}")
        return 0
    except KeyboardInterrupt:
        print("[ERROR] Foreground window probe interrupted by user")
        return 130
    except Exception as exc:
        print(f"[ERROR] Foreground window probe failed: {type(exc).__name__}: {exc}")
        return 1


def cmd_project_diagnostics_tangible_roadmap_panel(args: argparse.Namespace) -> int:
    from automation_studio.project_diagnostics_tangible_roadmap_panel import (
        render_project_diagnostics_tangible_roadmap_panel,
        run_project_diagnostics_tangible_roadmap_panel,
        validate_project_diagnostics_tangible_roadmap_panel,
        write_project_diagnostics_tangible_roadmap_panel,
    )

    payload = run_project_diagnostics_tangible_roadmap_panel(
        self_test=bool(args.self_test),
        frames=int(args.frames),
        seed=int(args.seed),
    )
    valid, errors = validate_project_diagnostics_tangible_roadmap_panel(payload)
    payload["validation_errors"] = errors
    json_path, text_path = write_project_diagnostics_tangible_roadmap_panel(payload, args.output_dir)
    if bool(args.print):
        print(render_project_diagnostics_tangible_roadmap_panel(payload), end="")
    if bool(args.check) and not valid:
        print(f"[ERROR] Project Diagnostics Tangible Roadmap Panel failed: {payload.get('terminal_reason', '')} errors={errors}")
        print(f"[INFO] report: {json_path} / {text_path}")
        return 1
    visible = payload.get("visible_touchpoint_summary") or {}
    runner = payload.get("runner_isolation_summary") or {}
    blocked = payload.get("blocked_attempt_summary") or {}
    print(
        "[OK] Project Diagnostics Tangible Roadmap Panel verified: "
        f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
        f"touchpoints={visible.get('touchpoints_safe_to_show')}/{visible.get('touchpoints')} "
        f"tab={visible.get('tab_label')} read_only={visible.get('read_only_text_widget')} "
        f"runner_checks={runner.get('passed')}/{runner.get('checks')} "
        f"legacy_runner_modified={runner.get('legacy_runner_modified')} "
        f"runtime_plan_changed={runner.get('runtime_plan_changed')} "
        f"runner_v2_changed={runner.get('runner_v2_changed')} "
        f"detection_bus_changed={runner.get('detection_bus_changed')} "
        f"hotpath={payload.get('runner_hotpath_wired')} "
        f"file_read={payload.get('file_read')} "
        f"image_opened={payload.get('image_opened')} "
        f"real_capture={payload.get('real_capture_performed')} "
        f"real_input={payload.get('real_input')} "
        f"blocked={blocked.get('blocked')}/{blocked.get('attempts')} "
        f"report={json_path}"
    )
    return 0


def cmd_debug_snapshot_privacy_export_consent_envelope(args: argparse.Namespace) -> int:
    from automation_studio.debug_snapshot_privacy_export_consent_envelope import (
        render_debug_snapshot_privacy_export_consent_envelope,
        run_debug_snapshot_privacy_export_consent_envelope,
        validate_debug_snapshot_privacy_export_consent_envelope,
        write_debug_snapshot_privacy_export_consent_envelope,
    )

    payload = run_debug_snapshot_privacy_export_consent_envelope(
        self_test=bool(args.self_test),
        frames=int(args.frames),
        consent_ttl_ms=float(args.consent_ttl_ms),
        project_scope=str(args.project_scope),
        seed=int(args.seed),
    )
    valid, errors = validate_debug_snapshot_privacy_export_consent_envelope(payload)
    payload["validation_errors"] = errors
    json_path, text_path = write_debug_snapshot_privacy_export_consent_envelope(payload, args.output_dir)
    if bool(args.print):
        print(render_debug_snapshot_privacy_export_consent_envelope(payload), end="")
    if bool(args.check) and not valid:
        print(f"[ERROR] Debug Snapshot Privacy / Export Consent Envelope failed: {payload.get('terminal_reason', '')} errors={errors}")
        print(f"[INFO] report: {json_path} / {text_path}")
        return 1
    prereq = payload.get("prerequisite_retention_redaction_summary") or {}
    manifest = payload.get("consent_manifest_summary") or {}
    consent = payload.get("consent_policy_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    project_path = payload.get("project_path_summary") or {}
    export = payload.get("export_policy_summary") or {}
    blocked = payload.get("blocked_privacy_export_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    print(
        "[OK] Debug Snapshot Privacy / Export Consent Envelope verified: "
        f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
        f"frames={payload.get('frames')} "
        f"prereq_ok={prereq.get('ok')} retained={prereq.get('retained_files')} redaction_pixels={prereq.get('redaction_pixels')} path={prereq.get('path_materialized')} "
        f"manifest={manifest.get('metadata_only_fields')}/{manifest.get('fields')} "
        f"consent={consent.get('fail_closed')}/{consent.get('cases')} explicit={consent.get('explicit_consent_required')} ack={consent.get('operator_ack_required')} granted={consent.get('consent_granted')} "
        f"privacy={privacy.get('metadata_visible')}/{privacy.get('cases')} override={privacy.get('privacy_override_allowed')} unredacted={privacy.get('unredacted_payload_allowed')} "
        f"project_path={project_path.get('fail_closed')}/{project_path.get('cases')} materialized={project_path.get('path_materialized')} outside={project_path.get('outside_project_allowed')} "
        f"export={export.get('fail_closed')}/{export.get('cases')} files={export.get('file_written')} clipboard={export.get('clipboard_written')} network={export.get('network_exported')} "
        f"blocked={blocked.get('blocked')}/{blocked.get('attempts')} "
        f"promotion_state={review.get('promotion_state')} "
        f"process_started={payload.get('native_capture_host_process_started')} "
        f"ipc_channel={payload.get('ipc_channel_open')} "
        f"wgc={payload.get('wgc_backend_enabled')} "
        f"dxgi={payload.get('dxgi_backend_enabled')} "
        f"consent_granted={payload.get('debug_snapshot_export_consent_granted')} "
        f"export_file={payload.get('debug_snapshot_export_file_written')} "
        f"path_materialized={payload.get('debug_snapshot_export_path_materialized')} "
        f"hotpath={payload.get('hotpath_enabled')} "
        f"frame_payload={payload.get('frame_payload_attached')} "
        f"gpu_resource_held={payload.get('gpu_resource_held')} "
        f"runtime_changed={payload.get('runtime_semantics_changed')} "
        f"live_dispatch={payload.get('ready_for_live_dispatch')} "
        f"real_input={payload.get('real_input')}"
    )
    print(f"[OK] report: {json_path} / {text_path}")
    return 0


def cmd_native_capturehost_launch_config_skeleton(args: argparse.Namespace) -> int:
    from automation_studio.native_capturehost_launch_config_skeleton import (
        render_native_capturehost_launch_config_skeleton,
        run_native_capturehost_launch_config_skeleton,
        validate_native_capturehost_launch_config_skeleton,
        write_native_capturehost_launch_config_skeleton,
    )

    payload = run_native_capturehost_launch_config_skeleton(
        self_test=bool(args.self_test),
        frames=int(args.frames),
        max_age_ms=float(args.max_age_ms),
        seed=int(args.seed),
    )
    valid, errors = validate_native_capturehost_launch_config_skeleton(payload)
    payload["validation_errors"] = errors
    json_path, text_path = write_native_capturehost_launch_config_skeleton(payload, args.output_dir)
    if bool(args.print):
        print(render_native_capturehost_launch_config_skeleton(payload), end="")
    if bool(args.check) and not valid:
        print(f"[ERROR] Native CaptureHost Launch Config Skeleton failed: {payload.get('terminal_reason', '')} errors={errors}")
        print(f"[INFO] report: {json_path} / {text_path}")
        return 1
    fields = payload.get("launch_config_field_summary") or {}
    validation = payload.get("config_validation_summary") or {}
    lifecycle = payload.get("lifecycle_plan_summary") or {}
    blocked = payload.get("blocked_launch_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    prereq = payload.get("prerequisite_fallback_rollback") or {}
    print(
        "[OK] Native CaptureHost Launch Config Skeleton verified: "
        f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
        f"frames={payload.get('frames')} "
        f"prereq_ok={prereq.get('ok')} "
        f"fields={fields.get('metadata_only_fields')}/{fields.get('fields')} "
        f"validation={validation.get('fail_closed_cases')}/{validation.get('cases')} "
        f"lifecycle_steps={lifecycle.get('steps')} launch_performed={lifecycle.get('launch_performed_steps')} "
        f"blocked_launch={blocked.get('blocked')}/{blocked.get('attempts')} "
        f"operator_status={review.get('operator_status')} "
        f"process_started={payload.get('native_capture_host_process_started')} "
        f"ipc_channel={payload.get('ipc_channel_open')} "
        f"heartbeat_live={payload.get('native_capture_host_heartbeat_live')} "
        f"wgc={payload.get('wgc_backend_enabled')} dxgi={payload.get('dxgi_backend_enabled')} "
        f"frame_payload={payload.get('frame_payload_attached')} "
        f"real_capture={payload.get('real_capture_performed')} "
        f"gpu_resource_held={payload.get('gpu_resource_held')} "
        f"runtime_changed={payload.get('runtime_semantics_changed')} "
        f"live_dispatch={payload.get('ready_for_live_dispatch')} "
        f"real_input={payload.get('real_input')}"
    )
    print(f"[OK] report: {json_path} / {text_path}")
    return 0


def cmd_native_capturehost_frame_metadata_envelope(args: argparse.Namespace) -> int:
    from automation_studio.native_capturehost_frame_metadata_envelope import (
        render_native_capturehost_frame_metadata_envelope,
        run_native_capturehost_frame_metadata_envelope,
        validate_native_capturehost_frame_metadata_envelope,
        write_native_capturehost_frame_metadata_envelope,
    )

    payload = run_native_capturehost_frame_metadata_envelope(
        self_test=bool(args.self_test),
        frames=int(args.frames),
        max_age_ms=float(args.max_age_ms),
        seed=int(args.seed),
    )
    valid, errors = validate_native_capturehost_frame_metadata_envelope(payload)
    payload["validation_errors"] = errors
    json_path, text_path = write_native_capturehost_frame_metadata_envelope(payload, args.output_dir)
    if bool(args.print):
        print(render_native_capturehost_frame_metadata_envelope(payload), end="")
    if bool(args.check) and not valid:
        print(f"[ERROR] Native CaptureHost Frame Metadata Envelope failed: {payload.get('terminal_reason', '')} errors={errors}")
        print(f"[INFO] report: {json_path} / {text_path}")
        return 1
    prereq = payload.get("prerequisite_session_summary") or {}
    fields = payload.get("frame_metadata_field_summary") or {}
    sequence = payload.get("frame_sequence_summary") or {}
    ttl = payload.get("ttl_max_age_summary") or {}
    dirty = payload.get("dirty_rect_drop_summary") or {}
    blocked = payload.get("blocked_frame_metadata_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    print(
        "[OK] Native CaptureHost Frame Metadata Envelope verified: "
        f"gates={payload.get('passed_gates')}/{payload.get('gates')} "
        f"frames={payload.get('frames')} "
        f"session_ok={prereq.get('session_ok')} "
        f"fields={fields.get('metadata_only_fields')}/{fields.get('fields')} "
        f"sequence={sequence.get('generation_checked_cases')}/{sequence.get('cases')} "
        f"ttl_checked={ttl.get('ttl_checked_cases')}/{ttl.get('cases')} "
        f"dirty_drop={dirty.get('dirty_rect_summary_only_cases')}/{dirty.get('cases')} "
        f"blocked_frame_metadata={blocked.get('blocked_successes')}/{blocked.get('blocked_attempts')} "
        f"promotion_state={review.get('promotion_state')} "
        f"native_process={payload.get('native_capture_host_process_started')} "
        f"ipc_channel={payload.get('ipc_channel_open')} "
        f"frame_metadata_promoted={payload.get('frame_metadata_envelope_promoted')} "
        f"frame_payload_attached={payload.get('frame_payload_attached')} "
        f"real_capture={payload.get('real_capture_performed')} "
        f"gpu_resource_held={payload.get('gpu_resource_held')} "
        f"runtime_changed={payload.get('runtime_semantics_changed')} "
        f"live_dispatch={payload.get('ready_for_live_dispatch')} "
        f"real_input={payload.get('real_input')}"
    )
    print(f"[OK] report: {json_path} / {text_path}")
    return 0


def cmd_local_regression_timing_summary(args: argparse.Namespace) -> int:
    from automation_studio.local_regression_timing import print_timing_summary

    return int(print_timing_summary(args.timing_file, top=args.top))


def cmd_debug_coverage(args: argparse.Namespace) -> int:
    from automation_studio.debug_coverage import print_debug_coverage

    execution_log = args.execution_log or None
    return int(print_debug_coverage(root=args.root, check=bool(args.check), execution_log=execution_log))


def cmd_debug_artifacts(args: argparse.Namespace) -> int:
    from automation_studio.debug_artifacts import print_debug_artifacts

    return int(print_debug_artifacts(root=args.root, check=bool(args.check), artifact_dir=args.artifact_dir))


def cmd_run_report(args: argparse.Namespace) -> int:
    from automation_studio.run_reports import print_run_report

    return int(print_run_report(root=args.root, check=bool(args.check), report_dir=args.report_dir, print_text=bool(args.print)))


def cmd_debug_surface_summary(args: argparse.Namespace) -> int:
    from automation_studio.debug_surface_summary import print_debug_surface_summary

    return int(print_debug_surface_summary(root=args.root, check=bool(args.check), summary_dir=args.summary_dir, print_text=bool(args.print)))


def cmd_ui_debug_surface(args: argparse.Namespace) -> int:
    from automation_studio.ui_debug_surface import print_ui_debug_surface

    return int(print_ui_debug_surface(root=args.root, check=bool(args.check)))


COMMANDS = (
    RegisteredCommand(
        spec=CommandSpec(
            name="window-foreground-probe",
            handler_name="cmd_window_foreground_probe",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="print the current foreground HWND/client rectangle for guarded pilot setup",
        ),
        arguments=(
            ArgumentSpec(("--countdown-seconds",), {"type": int, "default": 3, "help": "seconds to wait before probing so the user can focus the target window"}),
            ArgumentSpec(("--binding-generation",), {"type": int, "default": 1, "help": "process-local binding generation displayed in the probe report"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "return non-zero when the foreground window is not usable for the pilot"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print the foreground window probe report"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest/window_foreground_probe", "help": "directory for foreground window probe json/txt reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="project-diagnostics-tangible-roadmap-panel",
            handler_name="cmd_project_diagnostics_tangible_roadmap_panel",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="run the Project Diagnostics Tangible Roadmap / Runner Isolation Panel report",
        ),
        arguments=(
            ArgumentSpec(("--self-test",), {"action": "store_true", "help": "run deterministic tangible roadmap panel self-test; UI-visible read-only status only, no file read, no image open, no replay, no hotpath, no real capture/input"}),
            ArgumentSpec(("--frames",), {"type": int, "default": 12, "help": "synthetic prerequisite frame count"}),
            ArgumentSpec(("--seed",), {"type": int, "default": 20260616, "help": "deterministic self-test seed"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "return non-zero when tangible roadmap panel validation or gates fail"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print the Project Diagnostics Tangible Roadmap Panel report"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest/project_diagnostics_tangible_roadmap_panel", "help": "directory for tangible roadmap panel json/txt reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="debug-snapshot-privacy-export-consent-envelope",
            handler_name="cmd_debug_snapshot_privacy_export_consent_envelope",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="run the Debug Snapshot Privacy / Export Consent Envelope report",
        ),
        arguments=(
            ArgumentSpec(("--self-test",), {"action": "store_true", "help": "run deterministic debug snapshot privacy/export consent self-test; no files, no clipboard, no network, no pixels, no paths, no hotpath, no GPU resource, no real input"}),
            ArgumentSpec(("--frames",), {"type": int, "default": 12, "help": "number of synthetic privacy/export consent cases to cover"}),
            ArgumentSpec(("--consent-ttl-ms",), {"type": float, "default": 120000.0, "help": "metadata-only consent TTL budget in milliseconds; does not arm a timer"}),
            ArgumentSpec(("--project-scope",), {"default": "project_relative_runs_latest_only", "help": "metadata-only project export scope label; no path is materialized"}),
            ArgumentSpec(("--seed",), {"type": int, "default": 20260616, "help": "deterministic self-test seed"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "return non-zero when debug snapshot privacy/export consent validation or gates fail"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print the Debug Snapshot Privacy / Export Consent Envelope report"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest/debug_snapshot_privacy_export_consent_envelope", "help": "directory for Debug Snapshot Privacy / Export Consent Envelope json/txt reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="native-capturehost-launch-config-skeleton",
            handler_name="cmd_native_capturehost_launch_config_skeleton",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="run the Native CaptureHost launch config skeleton report",
        ),
        arguments=(
            ArgumentSpec(("--self-test",), {"action": "store_true", "help": "run deterministic report-only Native CaptureHost launch config skeleton self-test"}),
            ArgumentSpec(("--frames",), {"type": int, "default": 12, "help": "synthetic frame count for prerequisite fallback / rollback drill"}),
            ArgumentSpec(("--max-age-ms",), {"type": float, "default": 50.0, "help": "synthetic frame max age / ttl boundary"}),
            ArgumentSpec(("--seed",), {"type": int, "default": 20260616, "help": "deterministic seed"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "return non-zero if validation fails"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print the Native CaptureHost launch config skeleton report"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest/native_capturehost_launch_config_skeleton", "help": "directory for Native CaptureHost launch config skeleton json/txt reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="native-capturehost-frame-metadata-envelope",
            handler_name="cmd_native_capturehost_frame_metadata_envelope",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="run the Native CaptureHost frame metadata envelope report",
        ),
        arguments=(
            ArgumentSpec(("--self-test",), {"action": "store_true", "help": "run deterministic report-only frame metadata envelope self-test"}),
            ArgumentSpec(("--frames",), {"type": int, "default": 12, "help": "synthetic frame count for prerequisite session/token dry-run"}),
            ArgumentSpec(("--max-age-ms",), {"type": float, "default": 50.0, "help": "synthetic frame max age / ttl boundary"}),
            ArgumentSpec(("--seed",), {"type": int, "default": 20260616, "help": "deterministic seed"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "return non-zero if validation fails"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print the frame metadata envelope report"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest/native_capturehost_frame_metadata_envelope", "help": "directory for Native CaptureHost frame metadata envelope json/txt reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="local-regression-timing-summary",
            handler_name="cmd_local_regression_timing_summary",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="summarize local_regression_latest timing TSV",
        ),
        arguments=(
            ArgumentSpec(("--timing-file",), {"default": "runs/latest/local_regression_timing.tsv", "help": "TSV written by local_regression_latest.bat"}),
            ArgumentSpec(("--top",), {"type": int, "default": 20, "help": "number of slowest sections to print"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="debug-coverage",
            handler_name="cmd_debug_coverage",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="print/check one-click debug run coverage",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root containing run_all_debug_to_log.bat"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify run_all_debug_to_log.bat covers all required demo/meta checks"}),
            ArgumentSpec(("--execution-log",), {"default": "", "help": "also verify the produced debug execution log"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="debug-artifacts",
            handler_name="cmd_debug_artifacts",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="print/check Recognition Debug Artifact v1 files",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root containing runs/latest"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify required debug artifact files and fields"}),
            ArgumentSpec(("--artifact-dir",), {"default": "runs/latest", "help": "directory containing debug artifact JSON files"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="run-report",
            handler_name="cmd_run_report",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="print/check Run Report / Failure Report v2 files",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root containing runs/latest"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify required report files and fields"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print run_summary.txt and failure_report.txt after the header"}),
            ArgumentSpec(("--report-dir",), {"default": "runs/latest", "help": "directory containing report files"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="debug-surface-summary",
            handler_name="cmd_debug_surface_summary",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="print/check compact UI-readable debug surface summary files",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root containing runs/latest"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify required debug surface summary files and fields"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print debug_surface_summary.txt after the header"}),
            ArgumentSpec(("--summary-dir",), {"default": "runs/latest", "help": "directory containing debug surface summary files"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="ui-debug-surface",
            handler_name="cmd_ui_debug_surface",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module=_OWNER,
            help="check Qt UI Debug Surface v1 wiring",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify RuntimeDebugPanel report surface wiring"}),
        ),
    ),
)


__all__ = ["COMMANDS"]
