from __future__ import annotations

"""Phase 18B launcher convenience: ensure the local Ollama backend is running.

Validation tooling only.  This helper never installs or pulls models and is not
part of Automation Studio's product runtime.  It first probes the configured
local Ollama API.  If the API is unreachable on Windows, it starts a detached
``ollama serve`` process using an already-installed Ollama executable and waits
for the API to become reachable.  The service is intentionally left running
for later local-model use.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest


DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_WAIT_SECONDS = 20.0
POLL_SECONDS = 0.25


def _api_reachable(base_url: str, *, timeout_seconds: float = 0.75) -> tuple[bool, str]:
    url = str(base_url).rstrip("/") + "/api/tags"
    req = urlrequest.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "AutomationStudio-Phase18B-OllamaBootstrap/1"},
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout_seconds) as response:
            raw = response.read()
    except urlerror.HTTPError as exc:
        return False, f"OLLAMA_HTTP_ERROR:{exc.code}"
    except urlerror.URLError as exc:
        return False, f"OLLAMA_NETWORK_ERROR:{exc.reason}"
    except Exception as exc:
        return False, f"OLLAMA_PROBE_ERROR:{type(exc).__name__}:{exc}"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return False, f"OLLAMA_TAGS_JSON_INVALID:{type(exc).__name__}:{exc}"
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return False, "OLLAMA_TAGS_PAYLOAD_INVALID"
    return True, ""


def _candidate_paths() -> list[Path]:
    candidates: list[Path] = []
    which = shutil.which("ollama")
    if which:
        candidates.append(Path(which))

    local_app_data = str(os.environ.get("LOCALAPPDATA", "") or "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe")

    program_files = str(os.environ.get("PROGRAMFILES", "") or "").strip()
    if program_files:
        candidates.append(Path(program_files) / "Ollama" / "ollama.exe")

    program_files_x86 = str(os.environ.get("PROGRAMFILES(X86)", "") or "").strip()
    if program_files_x86:
        candidates.append(Path(program_files_x86) / "Ollama" / "ollama.exe")

    deduped: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = os.path.normcase(str(path.expanduser()))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path.expanduser())
    return deduped


def _find_ollama_executable() -> Path | None:
    for candidate in _candidate_paths():
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _spawn_detached_serve(executable: Path) -> subprocess.Popen[Any]:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    return subprocess.Popen([str(executable), "serve"], **kwargs)


def ensure_local_ollama(
    *,
    base_url: str = DEFAULT_BASE_URL,
    wait_seconds: float = DEFAULT_WAIT_SECONDS,
) -> dict[str, Any]:
    reachable, probe_error = _api_reachable(base_url)
    if reachable:
        return {
            "ok": True,
            "already_running": True,
            "started": False,
            "base_url": base_url,
            "executable": "",
            "pid": 0,
            "error": "",
        }

    if os.name != "nt":
        return {
            "ok": False,
            "already_running": False,
            "started": False,
            "base_url": base_url,
            "executable": "",
            "pid": 0,
            "error": f"OLLAMA_AUTOSTART_WINDOWS_ONLY:{probe_error}",
        }

    executable = _find_ollama_executable()
    if executable is None:
        return {
            "ok": False,
            "already_running": False,
            "started": False,
            "base_url": base_url,
            "executable": "",
            "pid": 0,
            "error": "OLLAMA_EXECUTABLE_NOT_FOUND",
        }

    try:
        process = _spawn_detached_serve(executable)
    except Exception as exc:
        return {
            "ok": False,
            "already_running": False,
            "started": False,
            "base_url": base_url,
            "executable": str(executable),
            "pid": 0,
            "error": f"OLLAMA_START_FAILED:{type(exc).__name__}:{exc}",
        }

    deadline = time.monotonic() + max(0.5, float(wait_seconds))
    last_error = probe_error
    while time.monotonic() < deadline:
        reachable, last_error = _api_reachable(base_url)
        if reachable:
            return {
                "ok": True,
                "already_running": False,
                "started": True,
                "base_url": base_url,
                "executable": str(executable),
                "pid": int(process.pid or 0),
                "error": "",
            }
        # If the process exits immediately, do not wait out the whole budget.
        try:
            return_code = process.poll()
        except Exception:
            return_code = None
        if return_code is not None:
            return {
                "ok": False,
                "already_running": False,
                "started": True,
                "base_url": base_url,
                "executable": str(executable),
                "pid": int(process.pid or 0),
                "error": f"OLLAMA_SERVE_EXITED:{return_code}:{last_error}",
            }
        time.sleep(POLL_SECONDS)

    return {
        "ok": False,
        "already_running": False,
        "started": True,
        "base_url": base_url,
        "executable": str(executable),
        "pid": int(process.pid or 0),
        "error": f"OLLAMA_START_TIMEOUT:{last_error}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ensure the already-installed local Ollama service is running")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--wait-seconds", type=float, default=DEFAULT_WAIT_SECONDS)
    args = parser.parse_args(argv)

    result = ensure_local_ollama(base_url=args.base_url, wait_seconds=args.wait_seconds)
    if result["ok"]:
        if result["already_running"]:
            print(f"[OK] Ollama API already reachable: {result['base_url']}")
        else:
            print(f"[OK] Started local Ollama backend: pid={result['pid']} executable={result['executable']}")
            print(f"[OK] Ollama API is now reachable: {result['base_url']}")
            print("[INFO] The local Ollama backend is intentionally left running after this validation gate.")
        return 0

    print(f"[BLOCKED] Could not ensure local Ollama backend: {result['error']}")
    if result.get("executable"):
        print(f"[INFO] executable={result['executable']}")
    else:
        print("[INFO] Ollama must already be installed; this helper never installs Ollama or downloads models.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
