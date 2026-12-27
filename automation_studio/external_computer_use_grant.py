"""User-owned local authorization grant for external Computer Use callers.

An external MCP client may only read or use an active grant created locally by
the user; it can never mint, extend, or widen a grant on its own.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import sys
from tempfile import mkstemp
import time
from typing import Any, Mapping
from uuid import uuid4

from automation_studio.computer_use_action import ComputerUsePolicy, WindowRule
from automation_studio.input_backend_registry import FOREGROUND_POINTER_MODES
from automation_studio.resident_product_process import default_resident_state_dir
from provider_workers.computer_use_protocol import ACTION_FIELDS


EXTERNAL_COMPUTER_USE_GRANT_SCHEMA = "external_computer_use_grant_v0_1"
EXTERNAL_COMPUTER_USE_GRANT_FILENAME = "external_computer_use_grant.json"
EXTERNAL_COMPUTER_USE_DEFAULT_ACTIONS = tuple(
    name for name in ACTION_FIELDS if name not in {"launch_application", "mcp_call"}
)
EXTERNAL_COMPUTER_USE_ALLOWED_ACTIONS = frozenset(EXTERNAL_COMPUTER_USE_DEFAULT_ACTIONS)
MIN_TTL_MINUTES = 1
MAX_TTL_MINUTES = 240
MIN_MAX_TURNS = 1
MAX_MAX_TURNS = 4096
DEFAULT_NEW_GRANT_POINTER_MODE = "win32_sendinput" if sys.platform == "win32" else "set_cursor_pos"


@dataclass(frozen=True)
class ExternalComputerUseGrant:
    grant_id: str
    created_at_ms: int
    expires_at_ms: int
    revoked: bool = False
    confirmed_real_input: bool = False
    monitor_index: int = 0
    any_visible_window: bool = False
    use_resident_bound_window: bool = False
    window_rules: tuple[dict[str, Any], ...] = ()
    allowed_actions: tuple[str, ...] = EXTERNAL_COMPUTER_USE_DEFAULT_ACTIONS
    coordinate_grid_overlay: bool = True
    max_turns: int = 60
    schema: str = EXTERNAL_COMPUTER_USE_GRANT_SCHEMA
    pointer_mode: str = DEFAULT_NEW_GRANT_POINTER_MODE

    def __post_init__(self) -> None:
        if self.schema != EXTERNAL_COMPUTER_USE_GRANT_SCHEMA:
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if not isinstance(self.grant_id, str) or not self.grant_id.strip():
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if any(type(flag) is not bool for flag in (
            self.revoked, self.confirmed_real_input, self.any_visible_window,
            self.use_resident_bound_window, self.coordinate_grid_overlay,
        )):
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if any(type(val) is not int for val in (self.created_at_ms, self.expires_at_ms, self.monitor_index, self.max_turns)):
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if self.created_at_ms <= 0 or self.expires_at_ms <= self.created_at_ms:
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if self.monitor_index < 0 or not MIN_MAX_TURNS <= self.max_turns <= MAX_MAX_TURNS:
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        if not self.allowed_actions or set(self.allowed_actions) - EXTERNAL_COMPUTER_USE_ALLOWED_ACTIONS:
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_ACTIONS_INVALID")
        if self.pointer_mode not in FOREGROUND_POINTER_MODES:
            raise ValueError("FOREGROUND_POINTER_MODE_INVALID")
        if not (self.any_visible_window or self.use_resident_bound_window or self.window_rules):
            raise ValueError("EXTERNAL_COMPUTER_USE_TARGET_REQUIRED")
        for rule in self.window_rules:
            if not isinstance(rule, Mapping) or not isinstance(rule.get("process"), str) or not rule["process"].strip():
                raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
            hwnd = rule.get("hwnd")
            if hwnd is not None and (type(hwnd) is not int or hwnd <= 0):
                raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["window_rules"] = [dict(rule) for rule in self.window_rules]
        data["allowed_actions"] = list(self.allowed_actions)
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ExternalComputerUseGrant:
        if not isinstance(raw, Mapping):
            raise ValueError("EXTERNAL_COMPUTER_USE_GRANT_INVALID")
        rules = tuple(
            {
                "process": str(item.get("process", "")).strip(),
                "title_contains": str(item.get("title_contains", "")),
                "sensitive": bool(item.get("sensitive", False)),
                **({"hwnd": item["hwnd"]} if item.get("hwnd") is not None else {}),
            }
            for item in (raw.get("window_rules") or ())
            if isinstance(item, Mapping)
        )
        actions = tuple(str(name) for name in (raw.get("allowed_actions") or ()))
        return cls(
            grant_id=str(raw.get("grant_id", "")),
            created_at_ms=raw.get("created_at_ms"),
            expires_at_ms=raw.get("expires_at_ms"),
            revoked=raw.get("revoked", False),
            confirmed_real_input=raw.get("confirmed_real_input", False),
            monitor_index=raw.get("monitor_index", 0),
            any_visible_window=raw.get("any_visible_window", False),
            use_resident_bound_window=raw.get("use_resident_bound_window", False),
            window_rules=rules,
            allowed_actions=actions,
            coordinate_grid_overlay=raw.get("coordinate_grid_overlay", True),
            max_turns=raw.get("max_turns", 60),
            schema=str(raw.get("schema", "")),
            pointer_mode=raw.get("pointer_mode", "set_cursor_pos"),
        )


def grant_file_path(state_dir: str | Path) -> Path:
    return Path(state_dir).expanduser().resolve() / EXTERNAL_COMPUTER_USE_GRANT_FILENAME


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = mkstemp(dir=path.parent, prefix=".ext_cu_grant_")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def create_external_computer_use_grant(
    *,
    confirmed_real_input: bool = False,
    ttl_minutes: int = 30,
    monitor_index: int = 0,
    window_rules: tuple[dict[str, Any], ...] | list[dict[str, Any]] = (),
    any_visible_window: bool = False,
    use_resident_bound_window: bool = False,
    allowed_actions: tuple[str, ...] | list[str] = EXTERNAL_COMPUTER_USE_DEFAULT_ACTIONS,
    coordinate_grid_overlay: bool = True,
    max_turns: int = 60,
    pointer_mode: str = DEFAULT_NEW_GRANT_POINTER_MODE,
    now_ms: int | None = None,
) -> ExternalComputerUseGrant:
    if type(ttl_minutes) is not int or not MIN_TTL_MINUTES <= ttl_minutes <= MAX_TTL_MINUTES:
        raise ValueError("EXTERNAL_COMPUTER_USE_TTL_INVALID")
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    return ExternalComputerUseGrant(
        grant_id=uuid4().hex,
        created_at_ms=now,
        expires_at_ms=now + ttl_minutes * 60_000,
        revoked=False,
        confirmed_real_input=confirmed_real_input,
        monitor_index=monitor_index,
        any_visible_window=any_visible_window,
        use_resident_bound_window=use_resident_bound_window,
        window_rules=tuple(dict(item) for item in window_rules),
        allowed_actions=tuple(allowed_actions),
        coordinate_grid_overlay=coordinate_grid_overlay,
        max_turns=max_turns,
        pointer_mode=pointer_mode,
    )


def save_external_computer_use_grant(state_dir: str | Path, grant: ExternalComputerUseGrant) -> Path:
    return _atomic_write_json(grant_file_path(state_dir), grant.to_dict())


def revoke_external_computer_use_grant(state_dir: str | Path) -> bool:
    path = grant_file_path(state_dir)
    if not path.is_file():
        return False
    try:
        grant = ExternalComputerUseGrant.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return True
    if not grant.revoked:
        data = grant.to_dict()
        data["revoked"] = True
        _atomic_write_json(path, data)
    return True


def load_active_external_computer_use_grant(
    state_dir: str | Path, *, now_ms: int | None = None,
) -> tuple[ExternalComputerUseGrant | None, str]:
    path = grant_file_path(state_dir)
    if not path.is_file():
        return None, "EXTERNAL_COMPUTER_USE_NOT_AUTHORIZED"
    try:
        grant = ExternalComputerUseGrant.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None, "EXTERNAL_COMPUTER_USE_GRANT_INVALID"
    if grant.revoked:
        return None, "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    if now >= grant.expires_at_ms:
        return None, "EXTERNAL_COMPUTER_USE_GRANT_EXPIRED"
    return grant, ""


def resolve_grant_policy(
    grant: ExternalComputerUseGrant, *, resident_window_snapshot: Mapping[str, Any] | None = None,
) -> ComputerUsePolicy:
    rules = [
        WindowRule(
            process=str(item["process"]),
            title_contains=str(item.get("title_contains", "")),
            sensitive=bool(item.get("sensitive", False)),
            hwnd=item.get("hwnd"),
        )
        for item in grant.window_rules
    ]
    if grant.use_resident_bound_window:
        lease = (resident_window_snapshot or {}).get("runtime_lease")
        status = str((resident_window_snapshot or {}).get("status", ""))
        blocked = bool((resident_window_snapshot or {}).get("runtime_resolution_blocked", False))
        if status != "BOUND" or blocked or not isinstance(lease, Mapping):
            raise ValueError("EXTERNAL_COMPUTER_USE_BOUND_WINDOW_REQUIRED")
        hwnd = lease.get("runtime_hwnd")
        exe = str(lease.get("process_executable", "") or "").strip()
        if type(hwnd) is not int or hwnd <= 0 or not exe:
            raise ValueError("EXTERNAL_COMPUTER_USE_BOUND_WINDOW_REQUIRED")
        rules.append(WindowRule(process=PureWindowsPath(exe).name, hwnd=hwnd))
    return ComputerUsePolicy(
        windows=tuple(rules),
        monitor_index=grant.monitor_index,
        allowed_actions=grant.allowed_actions,
        confirmed_real_input=grant.confirmed_real_input,
        any_visible_window=grant.any_visible_window,
        coordinate_grid_overlay=grant.coordinate_grid_overlay,
        pointer_mode=grant.pointer_mode,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("revoke")
    grant_cmd = sub.add_parser("grant")
    grant_cmd.add_argument("--window", action="append", default=[], metavar="PROCESS[=TITLE]")
    grant_cmd.add_argument("--bound-window", action="store_true")
    grant_cmd.add_argument("--any-window", action="store_true")
    grant_cmd.add_argument("--monitor", type=int, default=0)
    grant_cmd.add_argument("--confirm-real-input", action="store_true")
    grant_cmd.add_argument("--ttl-minutes", type=int, default=30)
    grant_cmd.add_argument("--max-turns", type=int, default=60)
    grant_cmd.add_argument("--no-grid", action="store_true")
    grant_cmd.add_argument("--pointer-mode", choices=FOREGROUND_POINTER_MODES, default=DEFAULT_NEW_GRANT_POINTER_MODE)
    args = parser.parse_args(argv)
    state_dir = default_resident_state_dir(cwd=args.project_root.resolve())
    if args.command == "revoke":
        revoked = revoke_external_computer_use_grant(state_dir)
        print(json.dumps({"ok": True, "revoked": revoked}, ensure_ascii=False))
        return 0
    if args.command == "status":
        grant, reason = load_active_external_computer_use_grant(state_dir)
        print(json.dumps({"authorized": grant is not None, "reason": reason,
                          "grant": grant.to_dict() if grant is not None else None}, ensure_ascii=False, indent=2))
        return 0
    rules = [
        {"process": proc.strip(), "title_contains": title}
        for proc, _, title in (item.partition("=") for item in args.window)
        if proc.strip()
    ]
    grant = create_external_computer_use_grant(
        confirmed_real_input=args.confirm_real_input,
        ttl_minutes=args.ttl_minutes,
        monitor_index=args.monitor,
        window_rules=rules,
        any_visible_window=args.any_window,
        use_resident_bound_window=args.bound_window,
        coordinate_grid_overlay=not args.no_grid,
        max_turns=args.max_turns,
        pointer_mode=args.pointer_mode,
    )
    path = save_external_computer_use_grant(state_dir, grant)
    print(json.dumps({"ok": True, "path": str(path), "grant": grant.to_dict()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
