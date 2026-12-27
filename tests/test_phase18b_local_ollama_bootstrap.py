from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _load_helper():
    path = _root() / "tools" / "phase18b_ensure_local_ollama.py"
    spec = importlib.util.spec_from_file_location("phase18b_ensure_local_ollama", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_phase18b_bootstrap_is_validation_only_and_never_installs_or_pulls() -> None:
    path = _root() / "tools" / "phase18b_ensure_local_ollama.py"
    source = path.read_text(encoding="utf-8")
    assert '"serve"' in source
    assert '"pull"' not in source
    assert '"install"' not in source
    assert "pip install" not in source
    assert "winget" not in source
    assert "shell=True" not in source
    assert "automation_studio.runtime_plan.runner" not in source


def test_phase18b_bootstrap_returns_immediately_when_api_is_already_reachable(monkeypatch) -> None:
    helper = _load_helper()
    monkeypatch.setattr(helper, "_api_reachable", lambda *_args, **_kwargs: (True, ""))
    monkeypatch.setattr(helper, "_find_ollama_executable", lambda: (_ for _ in ()).throw(AssertionError("must not resolve exe")))
    result = helper.ensure_local_ollama()
    assert result["ok"] is True
    assert result["already_running"] is True
    assert result["started"] is False


def test_phase18b_bootstrap_starts_exact_serve_and_waits_until_reachable(monkeypatch, tmp_path: Path) -> None:
    helper = _load_helper()
    executable = tmp_path / "ollama.exe"
    executable.write_bytes(b"fixture")
    probes = iter([(False, "refused"), (False, "refused"), (True, "")])
    monkeypatch.setattr(helper, "_api_reachable", lambda *_args, **_kwargs: next(probes))
    monkeypatch.setattr(helper.os, "name", "nt", raising=False)
    monkeypatch.setattr(helper, "_find_ollama_executable", lambda: executable)

    calls = []

    class _Proc:
        pid = 4321
        def poll(self):
            return None

    def _spawn(exe):
        calls.append(exe)
        return _Proc()

    monkeypatch.setattr(helper, "_spawn_detached_serve", _spawn)
    monkeypatch.setattr(helper.time, "sleep", lambda _seconds: None)
    result = helper.ensure_local_ollama(wait_seconds=3.0)
    assert result["ok"] is True
    assert result["started"] is True
    assert result["already_running"] is False
    assert result["pid"] == 4321
    assert calls == [executable]


def test_phase18b_spawn_contract_uses_detached_ollama_serve_not_shell(monkeypatch, tmp_path: Path) -> None:
    helper = _load_helper()
    executable = tmp_path / "ollama.exe"
    executable.write_bytes(b"fixture")
    captured = {}

    class _Proc:
        pid = 1

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(helper.subprocess, "Popen", fake_popen)
    helper._spawn_detached_serve(executable)
    assert captured["argv"] == [str(executable), "serve"]
    assert "shell" not in captured["kwargs"]
    assert captured["kwargs"]["stdin"] is subprocess.DEVNULL
    assert captured["kwargs"]["stdout"] is subprocess.DEVNULL
    assert captured["kwargs"]["stderr"] is subprocess.DEVNULL


def test_phase18b_main_launcher_auto_starts_before_readiness() -> None:
    source = (_root() / "scripts" / "run_phase18b_live_local_advisor_keep_open.bat").read_text(encoding="utf-8")
    start_pos = source.index("phase18b_ensure_local_ollama.py")
    readiness_pos = source.index("phase18b_live_local_advisor_gate --check")
    live_pos = source.index("phase18b_live_local_advisor_gate\n")
    assert start_pos < readiness_pos < live_pos
    assert "never downloads/pulls a model automatically" in source
