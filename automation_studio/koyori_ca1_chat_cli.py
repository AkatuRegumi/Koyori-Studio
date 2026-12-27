from __future__ import annotations

"""Tiny terminal chat surface for CA1 Resident Conversational Activation.

The CLI is intentionally a UI/client only. It keeps a bounded process-local
recent turn list and sends typed `koyori_chat` requests over the existing
Resident authenticated loopback control plane. It has no direct access to
Persona/Self/UserMemory stores, model providers, RuntimePlan, Runner, input or
shell execution.
"""

import argparse
from pathlib import Path
import sys
from typing import Any, Mapping

from automation_studio.resident_local_control import (
    CONTROL_KOYORI_CHAT,
    CONTROL_KOYORI_CHAT_HEALTH,
    ResidentLocalControlClient,
)
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.user_memory import DEFAULT_USER_SCOPE_ID


MAX_CLI_HISTORY_TURNS = 8


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Koyori CA1 terminal conversation")
    p.add_argument("--state-dir", default=None)
    p.add_argument("--user-scope-id", default=DEFAULT_USER_SCOPE_ID)
    p.add_argument("--timeout-s", type=float, default=40.0)
    p.add_argument("--health", action="store_true")
    return p


def _state_dir(raw: str | None) -> Path:
    return Path(raw).expanduser().resolve(strict=False) if raw else default_resident_state_dir()


def _print_health(result: Mapping[str, Any]) -> None:
    available = bool(result.get("available", False))
    provider = str(result.get("provider_id", "") or "")
    model = str(result.get("model_id", "") or "")
    persona = str(result.get("persona_id", "") or "")
    facts = int(result.get("admitted_user_fact_count", 0) or 0)
    status = "READY" if available else "NOT READY"
    print(f"[{status}] {persona} · {provider}/{model} · admitted user facts={facts}")


def run(args: argparse.Namespace) -> int:
    state_dir = _state_dir(args.state_dir)
    client = ResidentLocalControlClient(state_dir, timeout_s=max(1.0, float(args.timeout_s)))
    try:
        health_response = client.request(CONTROL_KOYORI_CHAT_HEALTH)
    except Exception as exc:
        print(f"[FAIL] Resident CA1 chat is unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("[INFO] Start the Resident first with scripts/start_koyori_resident_background.bat", file=sys.stderr)
        return 3
    if health_response.get("ok") is not True:
        print(f"[FAIL] CA1 health request failed: {health_response}", file=sys.stderr)
        return 4
    health = health_response.get("result", {})
    health = dict(health) if isinstance(health, Mapping) else {}
    _print_health(health)
    if args.health:
        return 0 if health.get("available") else 5
    if not health.get("available"):
        print("[FAIL] CA1 chat backend is not ready. Check the local Ollama/Qwen provider.", file=sys.stderr)
        return 5

    print()
    print("コヨリ CA1 — Resident Conversational Activation")
    print("输入 /exit 退出。当前对话历史只保存在这个终端进程内，不会自动写入 UserMemory。")
    print()

    history: list[dict[str, str]] = []
    while True:
        try:
            text = input("你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        if text.lower() in {"/exit", "/quit", "exit", "quit"}:
            return 0
        try:
            response = client.request(
                CONTROL_KOYORI_CHAT,
                {
                    "user_text": text,
                    "conversation_history": [dict(item) for item in history[-MAX_CLI_HISTORY_TURNS:]],
                    "user_scope_id": str(args.user_scope_id),
                },
            )
        except Exception as exc:
            print(f"コヨリ> （请求失败：{type(exc).__name__}: {exc}）")
            continue
        if response.get("ok") is not True:
            detail = ""
            result = response.get("result", {})
            if isinstance(result, Mapping):
                detail = str(result.get("detail", "") or "")
            print(f"コヨリ> （CA1 请求失败：{response.get('reason', 'CONTROL_FAILED')} {detail}）")
            continue
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        if result.get("ok") is not True:
            detail = str(result.get("detail", "") or "")
            print(f"コヨリ> （推理资源不可用：{result.get('reason', 'CA1_FAILED')} {detail}）")
            continue
        answer = str(result.get("answer", "") or "").strip() or "（没有生成可用回复）"
        print(f"コヨリ> {answer}")
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": answer})
        if len(history) > MAX_CLI_HISTORY_TURNS:
            del history[:-MAX_CLI_HISTORY_TURNS]


def main(argv: list[str] | None = None) -> int:
    return run(_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
