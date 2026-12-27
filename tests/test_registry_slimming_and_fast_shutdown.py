from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Event, Thread
import time
from types import SimpleNamespace

import pytest

from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest,
    compute_learned_capability_content_hash,
    load_learned_capability_manifest,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import (
    LEARNED_CAPABILITY_REGISTRY_CONTRACT,
    LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
    _build_indexes,
    _canonical_json,
    _flatten_scalars,
    _invalidate_compiled_registry,
    _sha256_payload,
    _state_hash,
    validate_learned_capability_registry_state,
)
from automation_studio.resident_local_control import CONTROL_SHUTDOWN, ResidentLocalControlClient
from automation_studio.resident_product_process import (
    EXIT_OK,
    PROCESS_STOPPED,
    ResidentProductProcess,
    wait_for_resident_running,
    wait_for_resident_stopped,
)
from automation_studio.system_audio_perception import (
    NowPlayingMedia,
    SystemAudioPerceptionService,
    read_windows_now_playing,
)
from tests.test_lc2_local_capability_registry_indexed_retrieval import _catalog_revision, _register_project


@contextmanager
def _loopback_http_server(handler_fn):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            status, body = handler_fn("GET", self.path, b"")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length else b""
            status, body = handler_fn("POST", self.path, raw)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _inject_heavy_terminal_evidence(library: LearnedBehaviorLibraryRepository) -> tuple[Path, str, dict, dict]:
    """Attach realistic heavy terminal_learning_evidence to an existing library manifest."""
    lib_state = library.load().state
    assert lib_state is not None and len(lib_state["entries"]) == 1
    entry = lib_state["entries"][0]
    manifest_path = library.root / entry["manifest_relative_path"]
    manifest = load_learned_capability_manifest(manifest_path)

    heavy_postcondition = {
        "schema": "scene_state_postcondition_verification_v0_1",
        "effect_state": "VERIFIED",
        "frames": [
            {
                "frame_index": idx,
                "observer_id": f"obs_{idx}",
                "payload": f"raw_observer_pixel_dump_{idx}_" + ("x" * 180),
            }
            for idx in range(200)
        ],
    }
    heavy_receipt = {
        "schema": "canonical_terminal_receipt_v0_1",
        "run_id": "run-heavy-1",
        "status": "SUCCEEDED",
        "steps": [{"step": idx, "detail": f"step_trace_{idx}_" + ("y" * 80)} for idx in range(80)],
    }

    raw_manifest = manifest.to_dict()
    raw_manifest["provenance"]["terminal_learning_evidence"] = {
        "truth": "ic5_verified",
        "review_id": "human:review:heavy-001",
        "review_revision": 2,
        "source_binding_hash": "sha256:" + "a" * 64,
        "postcondition_verification": heavy_postcondition,
        "canonical_terminal_receipt": heavy_receipt,
    }
    raw_manifest["content_hash"] = compute_learned_capability_content_hash(raw_manifest)
    updated_manifest = LearnedCapabilityManifest.from_dict(raw_manifest)
    save_learned_capability_manifest(updated_manifest, manifest_path, overwrite=True)
    new_manifest_sha = "sha256:" + sha256(manifest_path.read_bytes()).hexdigest()

    # Keep explicit library membership pointers synchronized with the updated manifest.
    lib_payload = json.loads(library.path.read_text(encoding="utf-8"))
    lib_payload["entries"][0]["manifest_sha256"] = new_manifest_sha
    lib_payload["entries"][0]["learned_capability_content_hash"] = updated_manifest.content_hash
    lib_payload["revision"] = int(lib_payload["revision"]) + 1
    canonical_lib = {k: v for k, v in lib_payload.items() if k != "state_hash"}
    lib_payload["state_hash"] = "sha256:" + sha256(_canonical_json(canonical_lib).encode("utf-8")).hexdigest()
    library.path.write_text(json.dumps(lib_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest_path, new_manifest_sha, heavy_postcondition, heavy_receipt


def test_cold_index_pass_decodes_once_and_publishes_compiled_registry(tmp_path, monkeypatch):
    from automation_studio import learned_capability_registry as registry_module
    from automation_studio import learned_capability_dependency_graph as graph_module
    from automation_studio import learned_capability_semantic_index as index_module

    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source", name="sample", message="sample skill")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    index = index_module.LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
    decoded = []
    decode = registry_module.decode_learned_capability_manifest

    def counted(raw):
        decoded.append(sha256(raw).hexdigest())
        return decode(raw)

    for module in (registry_module, graph_module, index_module):
        monkeypatch.setattr(module, "decode_learned_capability_manifest", counted)
    snapshot = index.synchronize()
    assert len(decoded) == len(snapshot["entries"]) == 1
    cached = registry_module._COMPILED_CACHE[registry.path.as_posix().casefold()]
    assert registry._compiled_unlocked() is cached
    assert index.synchronize() == snapshot
    assert len(decoded) == 1


def test_registry_compacts_heavy_terminal_learning_evidence_while_preserving_manifest_and_queries(tmp_path: Path) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source", name="heavy", message="heavy evidence skill")
    manifest_path, manifest_sha_before, heavy_postcondition, heavy_receipt = _inject_heavy_terminal_evidence(library)
    manifest_bytes_before = manifest_path.read_bytes()

    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    state = registry.synchronize(persist=True)
    registry_bytes = registry.path.stat().st_size

    # Manifest file on disk must remain byte-for-byte untouched with full evidence.
    assert manifest_path.read_bytes() == manifest_bytes_before
    assert "sha256:" + sha256(manifest_path.read_bytes()).hexdigest() == manifest_sha_before
    on_disk_manifest = load_learned_capability_manifest(manifest_path)
    assert len(on_disk_manifest.provenance["terminal_learning_evidence"]["postcondition_verification"]["frames"]) == 200
    assert len(on_disk_manifest.provenance["terminal_learning_evidence"]["canonical_terminal_receipt"]["steps"]) == 80

    # Derived registry replaces heavy raw evidence subtrees with deterministic SHA-256 digests.
    entry = state["entries"][0]
    tle = entry["provenance"]["terminal_learning_evidence"]
    assert "postcondition_verification" not in tle
    assert "canonical_terminal_receipt" not in tle
    assert tle["postcondition_verification_sha256"] == _sha256_payload(heavy_postcondition)
    assert tle["canonical_terminal_receipt_sha256"] == _sha256_payload(heavy_receipt)
    assert tle["review_id"] == "human:review:heavy-001"
    assert tle["source_binding_hash"] == "sha256:" + "a" * 64
    assert registry_bytes < 32_000 and registry_bytes < len(manifest_bytes_before) // 2, (
        f"expected compact derived registry, got {registry_bytes} bytes vs manifest {len(manifest_bytes_before)} bytes"
    )
    assert len(state["indexes"]["provenance_term"]) < 60

    # Identity & audit provenance queries still match cleanly via the compact inverted index.
    result = registry.query(
        LearnedCapabilityRegistryQuery.create(
            "q.compact_prov",
            required_provenance={
                "source_catalog_revision": _catalog_revision(),
                "terminal_learning_evidence": {
                    "review_id": "human:review:heavy-001",
                    "truth": "ic5_verified",
                    "postcondition_verification_sha256": _sha256_payload(heavy_postcondition),
                },
            },
        ),
        ensure_current=False,
    )
    assert len(result.matches) == 1
    assert registry.peek_metadata()["state_hash"] == state["state_hash"]


def test_legacy_bloated_registry_auto_rebuilds_compact_without_changing_library_revision(
    tmp_path: Path, monkeypatch
) -> None:
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_project(library, tmp_path / "source", name="legacy_bloat", message="bloated cache")
    manifest_path, _sha, heavy_postcondition, heavy_receipt = _inject_heavy_terminal_evidence(library)
    manifest = load_learned_capability_manifest(manifest_path)

    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    compact_state = registry.synchronize(persist=True)
    compact_size = registry.path.stat().st_size

    # Synthesize a valid legacy bloated registry file matching the exact same library revision/hash.
    bloated_entry_dict = deepcopy(compact_state["entries"][0])
    bloated_entry_dict["provenance"] = deepcopy(manifest.provenance)
    bloated_entry_dict["provenance_terms"] = list(_flatten_scalars(manifest.provenance))
    bloated_entry = LearnedCapabilityRegistryEntry.from_dict(bloated_entry_dict)
    bloated_entries = [bloated_entry.to_dict()]
    bloated_state = {
        "schema": LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
        "contract": LEARNED_CAPABILITY_REGISTRY_CONTRACT,
        "source_library_revision": compact_state["source_library_revision"],
        "source_library_state_hash": compact_state["source_library_state_hash"],
        "registry_revision": _sha256_payload(bloated_entries),
        "entries": bloated_entries,
        "indexes": _build_indexes((bloated_entry,)),
        "legacy_unindexed_paths": [],
    }
    bloated_state["state_hash"] = _state_hash(bloated_state)
    validate_learned_capability_registry_state(bloated_state)
    registry.path.write_text(json.dumps(bloated_state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _invalidate_compiled_registry(registry.path)
    bloated_size = registry.path.stat().st_size
    assert bloated_size > compact_size * 10

    # Synchronize must detect uncompacted provenance and rebuild automatically even with unchanged library revision.
    rebuilt = registry.synchronize(persist=True)
    assert rebuilt["source_library_revision"] == compact_state["source_library_revision"]
    assert rebuilt["registry_revision"] == compact_state["registry_revision"]
    assert registry.path.stat().st_size == compact_size

    # Once compacted, subsequent synchronize must reuse the compiled cache without reparsing manifests.
    import automation_studio.learned_capability_registry as registry_module

    monkeypatch.setattr(
        registry_module,
        "decode_learned_capability_manifest",
        lambda _p: (_ for _ in ()).throw(AssertionError("should not reparse manifest after compaction")),
    )
    again = registry.synchronize(persist=True)
    assert again["state_hash"] == rebuilt["state_hash"]


def test_companion_close_cancels_inflight_ollama_warmup_promptly(tmp_path: Path) -> None:
    warmup_entered = Event()
    release_server = Event()

    def handler(method: str, path: str, _body: bytes) -> tuple[int, bytes]:
        if path == "/api/version":
            return 200, b'{"version":"0.34.0"}'
        if path == "/api/chat":
            warmup_entered.set()
            release_server.wait(timeout=10.0)
            return 200, b'{"done":true}'
        return 404, b"{}"

    with _loopback_http_server(handler) as base_url:
        settings = KoyoriCompanionSettings(
            chat_backend="local_openai_http",
            local_chat_endpoint=base_url + "/v1/chat/completions",
            local_chat_model="gemma4-test",
            local_chat_keep_alive="3m",
            tts_enabled=False,
            vts_enabled=False,
            asr_enabled=False,
            music_companion_enabled=False,
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path / "companion")
        outcomes: list[dict] = []
        warmup_thread = Thread(target=lambda: outcomes.append(service.warmup_models()), daemon=True)
        warmup_thread.start()
        try:
            assert warmup_entered.wait(timeout=3.0), "warmup request never reached loopback server"
            t0 = time.perf_counter()
            service.close()
            close_elapsed_s = time.perf_counter() - t0
            warmup_thread.join(timeout=2.0)
            assert close_elapsed_s < 1.2, f"service.close() stalled on in-flight warmup: {close_elapsed_s:.2f}s"
            assert not warmup_thread.is_alive()
            assert outcomes and outcomes[0]["llm"][0] is False
        finally:
            release_server.set()
            service.close()
            warmup_thread.join(timeout=2.0)


def test_companion_close_tears_down_independent_backends_concurrently(tmp_path: Path) -> None:
    closed: list[str] = []

    class SlowAudio:
        def subscribe_audio(self, _cb):
            return 1

        def subscribe_media(self, _cb):
            return 2

        def unsubscribe_audio(self, _tok):
            pass

        def unsubscribe_media(self, _tok):
            pass

        def start(self, **_kw):
            pass

        def latest_media(self):
            return NowPlayingMedia()

        def close(self):
            time.sleep(0.35)
            closed.append("music")

    class SlowSpeech:
        provider = SimpleNamespace(close=lambda: (time.sleep(0.35), closed.append("speech_provider")))

        def close(self, *, timeout_s: float = 0.0):
            if timeout_s > 0:
                closed.append("speech")

    class SlowAsr:
        def close(self):
            time.sleep(0.35)
            closed.append("asr")

    class SlowVts:
        def set_music_rhythm(self, *_args):
            pass

        def disconnect(self):
            time.sleep(0.35)
            closed.append("vts")

    settings = KoyoriCompanionSettings(
        tts_enabled=False,
        vts_enabled=False,
        asr_enabled=False,
        music_companion_enabled=False,
    )
    service = KoyoriCompanionService(settings, base_dir=tmp_path / "companion")
    # Attach 4 independent slow backends (serial close would be >= 1.40s).
    service._audio = SlowAudio()
    service._injected_audio = None
    service.speech = SlowSpeech()
    service.asr = SlowAsr()
    service.vts = SlowVts()

    t0 = time.perf_counter()
    service.close()
    elapsed_s = time.perf_counter() - t0
    assert {"music", "speech_provider", "speech", "asr", "vts"} <= set(closed)
    assert elapsed_s < 0.90, f"expected concurrent teardown (<0.90s), got {elapsed_s:.2f}s"


def test_system_audio_stop_event_aborts_windows_smtc_poll_promptly() -> None:
    stop = Event()
    if os.name == "nt":
        # Immediately cancel an active SMTC PowerShell poll via stop_event.
        def trigger_stop() -> None:
            time.sleep(0.03)
            stop.set()

        t = Thread(target=trigger_stop, daemon=True)
        t.start()
        t0 = time.perf_counter()
        media = read_windows_now_playing(timeout_s=5.0, stop_event=stop)
        elapsed_s = time.perf_counter() - t0
        t.join(timeout=1.0)
        assert isinstance(media, NowPlayingMedia)
        assert elapsed_s < 0.60, f"SMTC poll did not abort promptly on stop_event: {elapsed_s:.2f}s"
    else:
        stop.set()
        assert isinstance(read_windows_now_playing(timeout_s=1.0, stop_event=stop), NowPlayingMedia)


def test_resident_orderly_shutdown_closes_auxiliary_once_and_finishes_fast(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident_state"
    proc = ResidentProductProcess(state_dir=state_dir)
    aux_calls = 0
    orig_close_aux = proc._close_auxiliary_services

    def counting_close_aux(*args, **kwargs):
        nonlocal aux_calls
        aux_calls += 1
        return orig_close_aux(*args, **kwargs)

    proc._close_auxiliary_services = counting_close_aux
    rc_holder: list[int] = []
    thread = Thread(target=lambda: rc_holder.append(proc.run()), daemon=True)
    thread.start()
    try:
        wait_for_resident_running(state_dir, timeout_s=10.0)
        t0 = time.perf_counter()
        resp = ResidentLocalControlClient(state_dir).request(CONTROL_SHUTDOWN, {"reason": "test_fast_shutdown"})
        assert resp.get("ok") is True
        stopped_status = wait_for_resident_stopped(state_dir, timeout_s=5.0)
        elapsed_s = time.perf_counter() - t0
        thread.join(timeout=5.0)
        assert not thread.is_alive()
        assert rc_holder == [EXIT_OK]
        assert stopped_status.get("process_state") == PROCESS_STOPPED
        assert aux_calls == 1, f"expected single auxiliary shutdown on clean exit, got {aux_calls}"
        assert elapsed_s < 1.0, f"Resident orderly shutdown took too long: {elapsed_s:.2f}s"
    finally:
        proc.request_stop("test_cleanup")
        thread.join(timeout=5.0)


def test_desktop_shell_stop_and_quit_skips_redundant_status_and_unregister(tmp_path: Path, monkeypatch) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

    from automation_studio import koyori_desktop_shell
    from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager

    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda _self: {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *_args: None)
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *_args: None)

    calls: list[str] = []
    before_trays = set(app.findChildren(QSystemTrayIcon))
    previous = (
        app.applicationName(),
        app.applicationVersion(),
        app.quitOnLastWindowClosed(),
        app.styleSheet(),
        app.palette(),
    )
    homes = []

    prompts = []

    def decline_exit(parent, title, message, buttons, default):
        prompts.append((title, message, default))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline_exit)

    def fake_stop_resident(self, *, timeout_s: float = 8.0, reason: str = ""):
        calls.append(f"stop_resident:{reason}")
        if not prompts:
            raise TimeoutError("private" * 50000)
        return SimpleNamespace(connected=False, process_state="STOPPED")

    def fake_unregister(self, surface_id: str):
        calls.append(f"unregister:{surface_id}")
        return {"ok": True}

    def fake_status(self):
        calls.append("status")
        return SimpleNamespace(
            connected=False,
            process_state="STOPPED",
            process_id=0,
            started_at_ms=0,
            updated_at_ms=0,
            learning_state="",
            learning_mode="",
            learning_session_id="",
            learning_target_hwnd=0,
            observation_state="OFFLINE",
            last_error="",
            status_age_ms=0,
            process_alive=False,
            control_state="UNAVAILABLE",
        )

    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController

    monkeypatch.setattr(KoyoriDesktopShellController, "stop_resident", fake_stop_resident)
    monkeypatch.setattr(KoyoriDesktopShellController, "unregister_auxiliary_surface", fake_unregister)
    monkeypatch.setattr(KoyoriDesktopShellController, "status", fake_status)

    def application_exec(_app):
        home = next(
            widget
            for widget in app.topLevelWidgets()
            if type(widget).__name__ == "ShellWindow" and widget.isVisible()
        )
        homes.append(home)
        home._aux_registered_resident_pid = 12345
        tray, = set(app.findChildren(QSystemTrayIcon)) - before_trays
        stop_quit = next(a for a in tray.contextMenu().actions() if a.text() == "停止 Resident 并退出")
        stop_quit.trigger()
        (title, message, default), = prompts
        assert "尚未确认" in title and "超时" in message
        assert "private" not in message and len(message) < 150
        assert default == QMessageBox.StandardButton.No
        assert not home.companion_host._closed
        calls.clear()
        stop_quit.trigger()
        assert home.companion_host._closed is True
        assert home._aux_registered_resident_pid == 0
        assert calls == ["stop_resident:desktop_shell_stop_and_quit"]
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = koyori_desktop_shell.build_parser().parse_args([
        "--project-root", str(tmp_path),
        "--state-dir", str(tmp_path / "resident"),
        "--no-autostart-resident",
    ])
    try:
        assert koyori_desktop_shell.run_desktop_shell(args) == 0
    finally:
        for home in homes:
            home.companion_host.close()
            home._status_refresh_lifetime.close()
            home.deleteLater()
        for tray in set(app.findChildren(QSystemTrayIcon)) - before_trays:
            tray.hide()
            tray.deleteLater()
        app.processEvents()
        app.setApplicationName(previous[0])
        app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2])
        app.setStyleSheet(previous[3])
        app.setPalette(previous[4])
