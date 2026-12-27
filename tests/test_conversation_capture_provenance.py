"""Canonical capture/FrameBus/SceneState/HTTP/Qt with synthetic backends, no Windows proof."""
import base64
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import inspect
import json
from pathlib import Path
import time

import pytest

from automation_studio import resident_local_control as control
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_visual_context import crop_rgb_screen_region
from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule, _FakeMssProvider
from test_conversation_body_handoff import SCENES
from test_conversation_explicit_observation import product, confirmed_body
from test_conversation_visual_input_diagnostic import install_screen, packed

ROOT = Path(__file__).resolve().parents[1]
WGC_SOURCE = ROOT / "examples/koyori_primary_window_wgc_context.blueprint_v2.json"


@contextmanager
def canonical_product(tmp_path, index, backend="wgc_window", *, occluded=False, unavailable=False, legacy_sdk=False, observer_registry=None):
    with product(tmp_path, SCENES[index]) as bundle:
        service, state, server, client, authority, windows, captures, visual, http = bundle
        expected = install_screen(server, authority, windows, captures, index)
        windows.windows[0] = replace(windows.windows[0], class_name="PhotoCanvas" if index else "TextEditor",
                                     dpi=144 if index else 96)
        windows.window_info = lambda hwnd: next((w for w in windows.windows if w.hwnd == hwnd), None)
        windows.is_window_minimized = lambda hwnd: False
        authority.bind_selected_hwnd(81)
        width, height = expected.width(), expected.height()
        clean = packed(expected)
        composite = bytes((191, 53, 117)) * width * height if occluded else clean
        module = _FakeWindowsCaptureModule(clean, width, height)
        construct = module.WindowsCapture
        sdk_arguments = []
        def sdk(**kwargs):
            sdk_arguments.append(kwargs)
            return construct(**kwargs)
        module.WindowsCapture = sdk
        if unavailable:
            module.WindowsCapture = lambda **k: (_ for _ in ()).throw(RuntimeError("WGC_TEST_UNAVAILABLE"))
        if legacy_sdk:
            def title_only_sdk(cursor_capture, draw_border, monitor_index, window_name):
                pytest.fail("An HWND-incompatible SDK was retried with window_name")
            module.WindowsCapture = title_only_sdk
        source = tmp_path / "configured-source.json"
        data = json.loads(WGC_SOURCE.read_text(encoding="utf-8"))
        transport = next(r for r in data["resources"] if r["resource_type"] == "capture_transport")
        transport["value"]["provider_id"] = backend
        source.write_text(json.dumps(data), encoding="utf-8")
        env = ResidentEnvironmentContext(capture_window_service=windows, windows_capture_module=module, observer_registry=observer_registry,
            mss_capture_provider=_FakeMssProvider(composite, width, height),
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot)
        env.configure(mode="ON_DEMAND", source_blueprint_path=source)
        env.test_sdk_arguments = sdk_arguments
        server._host.observation_capture_policy = env.observation_capture_policy
        def pair():
            captures.append(len(captures) + 1)
            return env.observe_fresh_with_detached_visual_frame()
        server._host.observe_environment_fresh_with_detached_visual_frame = pair
        try:
            yield bundle, env, clean if backend == "wgc_window" else composite
        finally:
            env.close()


def preview(client, state, *, diagnose=False):
    return client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, {"user_observation_request": {
        "session_id": state["session_id"], "revision": state["revision"], "diagnose_visual_input": diagnose,
    }, "confirmed": False})


def test_configured_policy_inspection_does_not_materialize_or_secretly_select_window_backend(tmp_path):
    env = ResidentEnvironmentContext(session_factory=lambda *a: pytest.fail("policy inspection created capture"))
    try:
        env.configure(mode="ON_DEMAND", source_blueprint_path=ROOT / "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json")
        desktop = env.observation_capture_policy()
        assert desktop["provider_id"] == "mss_virtual_desktop" and desktop["pixel_source"] == "SCREEN_COMPOSITE"
        env.configure(mode="ON_DEMAND", source_blueprint_path=WGC_SOURCE)
        window = env.observation_capture_policy()
        assert window["provider_id"] == "wgc_window" and window["target_role"] == "primary"
        assert window["fallback_policy"] == "none" and not window["automatic_backend_selection"]
        assert window["policy_ref"] != desktop["policy_ref"] and window == env.observation_capture_policy()
        assert not env.snapshot().active_observation_session_id
        data = json.loads(WGC_SOURCE.read_text(encoding="utf-8"))
        next(r for r in data["resources"] if r["resource_type"] == "capture_transport")["value"]["fallback_policy"] = "automatic"
        path = tmp_path / "invalid-fallback-source.json"; path.write_text(json.dumps(data), encoding="utf-8")
        env.configure(mode="ON_DEMAND", source_blueprint_path=path)
        with pytest.raises(Exception): env.observation_capture_policy()
    finally: env.close()


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("backend", ["wgc_window", "mss_window_client"])
@pytest.mark.parametrize("occluded", [False, True])
def test_same_canonical_path_reports_window_surface_versus_composite_without_claiming_visibility(tmp_path, monkeypatch, index, backend, occluded):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QImage
    with canonical_product(tmp_path, index, backend, occluded=occluded) as (bundle, env, expected):
        service, state, server, client, authority, windows, captures, visual, http = bundle
        before = deepcopy(service._sessions.load("local_owner"))
        p = preview(client, state, diagnose=True)
        assert p["ok"], p
        policy = p["result"]["capture_policy"]
        assert policy["provider_id"] == backend and policy["fallback_policy"] == "none"
        assert not captures and not http.requests and not env.snapshot().active_observation_session_id
        r = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(p["result"]))
        assert r["ok"] and r["result"]["ok"], r
        result = r["result"]; provenance = result["capture_provenance"]
        assert provenance["backend_id"] == backend and provenance["coordinate_space"] == "window_client"
        assert provenance["pixel_source"] == ("WINDOW_SURFACE" if backend == "wgc_window" else "SCREEN_COMPOSITE")
        assert provenance["occlusion_status"] == "UNKNOWN"
        assert provenance["source_generation"] >= 1 and provenance["backend_generation"] >= 1
        assert provenance["captured_at_monotonic"] > 0
        meta = provenance["source_metadata"]
        assert meta["product_window_target_lease_id"] == p["result"]["window_lease"]["lease_id"]
        assert meta["window_target_role"] == "primary" and str(meta["fallback_used"]) == "False"
        if backend == "wgc_window":
            assert env.test_sdk_arguments[0]["window_hwnd"] == 81 and env.test_sdk_arguments[0]["window_name"] is None
            assert meta["capture_target_selection"] == "exact_hwnd"
        assert result["client_crop_screen"] == p["result"]["window_lease"]["client_rect"]
        assert result["client_crop_frame"]["left"] == result["client_crop_frame"]["top"] == 0
        assert len(http.requests) == 1 and captures == [1]
        sent = base64.b64decode(http.requests[0]["messages"][-1]["images"][0])
        assert packed(QImage.fromData(sent, "PNG")) == expected
        assert result["visual_input_diagnostic"]["source_frame_manifest"]["capture_provenance"] == provenance
        assert service._sessions.load("local_owner") == before
        assert not result["direct_input_authority"] and not result["direct_runner_authority"]


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("failure", ["closed", "minimized", "moved", "resized", "dpi", "rebound", "expired",
    "policy_changed", "unavailable", "scene_backend", "scene_source_generation", "scene_backend_generation",
    "scene_device_generation", "scene_window_generation", "foreign_target", "foreign_window_generation", "fallback_marker",
    "sdk_without_hwnd", "old_title_selection"])
def test_target_policy_and_frame_identity_changes_fail_closed_before_vision_http(tmp_path, monkeypatch, index, failure):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from test_conversation_resident_self_context import NOW
    from automation_studio.resident_conversational_activation import OBSERVATION_REQUEST_TTL_MS
    with canonical_product(tmp_path, index, unavailable=failure == "unavailable", legacy_sdk=failure == "sdk_without_hwnd") as (bundle, env, expected):
        service, state, server, client, authority, windows, captures, visual, http = bundle
        p = preview(client, state); assert p["ok"], p
        if failure == "closed": windows.windows.clear()
        elif failure == "minimized": monkeypatch.setattr(windows, "is_window_minimized", lambda hwnd: True, raising=False)
        elif failure in {"moved", "resized", "dpi"}:
            w = windows.windows[0]
            rect = replace(w.client_rect, left=w.client_rect.left + 1) if failure == "moved" else replace(w.client_rect, right=w.client_rect.right + 1)
            windows.windows[0] = replace(w, dpi=w.dpi + 24) if failure == "dpi" else replace(w, client_rect=rect)
        elif failure == "rebound": authority.unbind(); authority.bind_selected_hwnd(81)
        elif failure == "expired": service._now_ms = lambda: NOW + OBSERVATION_REQUEST_TTL_MS + 1
        elif failure == "policy_changed":
            env.configure(mode="ON_DEMAND", source_blueprint_path=ROOT / "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json")
        elif failure.startswith("scene_") or failure in {"foreign_target", "foreign_window_generation", "fallback_marker", "old_title_selection"}:
            original = server._host.observe_environment_fresh_with_detached_visual_frame
            def altered_pair():
                observed, detached = original()
                if failure in {"foreign_target", "foreign_window_generation", "fallback_marker", "old_title_selection"}:
                    manifest = deepcopy(detached.frame_manifest)
                    key, value = {"foreign_target": ("product_window_target_lease_id", "another.window.lease"),
                                  "foreign_window_generation": ("product_window_generation", 999),
                                  "fallback_marker": ("fallback_used", True),
                                  "old_title_selection": ("capture_target_selection", "window_name")}[failure]
                    manifest["metadata"][key] = value
                    detached = replace(detached, frame_manifest=manifest)
                else:
                    scene = deepcopy(observed.scene_state)
                    key = "backend_id" if failure == "scene_backend" else failure[len("scene_"):]
                    scene["perception"]["frame_manifest"][key] = "wrong" if failure == "scene_backend" else 999
                    observed = replace(observed, scene_state=scene)
                return observed, detached
            server._host.observe_environment_fresh_with_detached_visual_frame = altered_pair
        before = deepcopy(service._sessions.load("local_owner"))
        r = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(p["result"]))
        assert not r["ok"] or not r["result"].get("ok"), r
        assert not http.requests and service._sessions.load("local_owner") == before
        assert not service.health()["active"]


@pytest.mark.parametrize("index", [0, 1])
def test_sdk_receives_exact_hwnd_even_when_an_unrelated_window_title_contains_the_target_title(tmp_path, monkeypatch, index):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    with canonical_product(tmp_path, index) as (bundle, env, expected):
        service, state, server, client, authority, windows, captures, visual, http = bundle
        windows.windows.append(replace(windows.windows[0], hwnd=99, class_name="UnrelatedApp",
            title=windows.windows[0].title + " - another application"))
        p = preview(client, state); assert p["ok"], p
        r = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(p["result"]))
        assert r["ok"] and r["result"]["ok"], r
        assert env.test_sdk_arguments[0]["window_hwnd"] == 81 and env.test_sdk_arguments[0]["window_name"] is None
        assert r["result"]["capture_provenance"]["source_metadata"]["capture_target_selection"] == "exact_hwnd"


@pytest.mark.parametrize("index", [0, 1])
def test_capture_session_rebuild_uses_new_materialization_and_cannot_replay_old_observation(tmp_path, monkeypatch, index):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    with canonical_product(tmp_path, index) as (bundle, env, expected):
        service, state, server, client, authority, windows, captures, visual, http = bundle
        p = preview(client, state); old_body = confirmed_body(p["result"])
        first = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, old_body)
        assert first["ok"] and first["result"]["ok"], first
        env.configure(mode="ON_DEMAND", source_blueprint_path=tmp_path / "configured-source.json")
        assert not client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, old_body)["ok"]
        p = preview(client, state)
        second = client.request(control.CONTROL_KOYORI_CHAT_OBSERVE, confirmed_body(p["result"]))
        assert second["ok"] and second["result"]["ok"], second
        assert first["result"]["capture_provenance"]["materialization_id"] != second["result"]["capture_provenance"]["materialization_id"]
        assert len(http.requests) == 2 and captures == [1, 2]


@pytest.mark.parametrize("rect", [dict(left=0, top=0, right=20, bottom=20), dict(left=-20, top=-20, right=0, bottom=0)])
def test_screen_crop_zero_is_not_replaced_with_negative_desktop_origin(rect):
    rgb = bytes(v for y in range(60) for x in range(60) for v in (x, y, x+y))
    w, h, actual, screen, frame = crop_rgb_screen_region(60, 60, rgb, capture_region=(-30, -30, 60, 60), region_screen=rect)
    assert (w, h) == (20, 20) and screen["left"] == rect["left"] and screen["right"] == rect["right"]
    expected = bytes(v for y in range(rect["top"]+30, rect["bottom"]+30)
                     for x in range(rect["left"]+30, rect["right"]+30) for v in (x, y, x+y))
    assert actual == expected


@pytest.mark.parametrize("index", [0, 1])
def test_qt_shows_actual_backend_and_composite_warning_in_preview_receipt_and_same_png(tmp_path, monkeypatch, index):
    from PySide6.QtWidgets import QApplication, QMessageBox, QLabel
    from automation_studio import resident_conversation_window as ui
    from automation_studio.ui_qt import global_hotkeys
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(ui.WindowsPowerShellSapiTTSProvider, "is_available", lambda self: False)
    monkeypatch.setattr(global_hotkeys, "GlobalRuntimeHotkeyManager", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no hooks")))
    backend = "wgc_window" if index == 0 else "mss_window_client"
    with canonical_product(tmp_path, index, backend, occluded=True) as (bundle, env, expected):
        service, state, server, client, authority, windows, captures, visual, http = bundle
        actual = control.ResidentLocalControlClient
        class Client:
            def __init__(self, *a, **k): self.client = actual(tmp_path / "control", timeout_s=12)
            def request(self, op, payload=None):
                if op in {control.CONTROL_KOYORI_CHAT_HEALTH, control.CONTROL_KOYORI_CHAT_SESSION_OPEN,
                    control.CONTROL_KOYORI_CHAT_SESSION_HISTORY, control.CONTROL_KOYORI_CHAT_OBSERVE,
                    control.CONTROL_KOYORI_CHAT_CANCEL, control.CONTROL_CONSULTATION_CANCEL}:
                    return self.client.request(op, payload)
                assert op != control.CONTROL_KOYORI_CHAT
                return {"ok": True, "result": {}}
        monkeypatch.setattr(ui, "ResidentLocalControlClient", Client)
        confirmations = []
        def confirm(*args, **kwargs): confirmations.append(args[2]); return QMessageBox.Yes
        monkeypatch.setattr(QMessageBox, "question", confirm)
        def drive(app):
            v = inspect.currentframe().f_back.f_locals
            def idle():
                end = time.monotonic() + 12
                while (v["busy"]["value"] or not v["session_state"]["ready"]) and time.monotonic() < end:
                    app.processEvents(); time.sleep(.002)
                assert not v["busy"]["value"] and v["session_state"]["ready"]
            idle(); before = deepcopy(service._sessions.load("local_owner"))
            v["visual_diagnostic"].setChecked(True); v["observe_bound_window"].click(); idle()
            assert backend in v["installed_skill_action_label"].text() and not captures
            if index: assert "屏幕合成区域" in v["installed_skill_action_label"].text()
            v["installed_skill_execute"].click(); idle()
            assert backend in confirmations[0] and backend in v["transcript"].toPlainText()
            labels = "\n".join(label.text() for label in v["diagnostic_windows"][0].findChildren(QLabel))
            assert backend in labels
            if index: assert "遮挡状态 UNKNOWN" in labels and "不保证无遮挡" in labels
            v["diagnostic_windows"][0].grab().save(str(tmp_path / ("capture_backend_qt_"+str(index)+".png")))
            assert captures == [1] and len(http.requests) == 1 and service._sessions.load("local_owner") == before
            v["window"].close(); return 0
        monkeypatch.setattr(QApplication, "exec", drive)
        assert ui.run_window(ui._parser().parse_args([]), tmp_path) == 0
