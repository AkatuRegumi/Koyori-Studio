from __future__ import annotations

import argparse
import importlib
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .command_spec import CommandSpec, RegistrationMode


@dataclass(frozen=True, slots=True)
class ArgumentSpec:
    flags: tuple[str, ...]
    kwargs: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class RegisteredCommand:
    spec: CommandSpec
    arguments: tuple[ArgumentSpec, ...] = ()

    def resolve_handler(self, handler_namespace: Mapping[str, Any] | None = None):
        self.spec.validate()
        if self.spec.registration_mode != RegistrationMode.REGISTRY:
            raise ValueError(f"command is not registry-owned: {self.spec.name}")

        if self.spec.owner_module == "main.py":
            if handler_namespace is None:
                raise ValueError(
                    f"registry command still depends on main.py handler namespace: {self.spec.name}"
                )
            handler = handler_namespace.get(self.spec.handler_name)
        else:
            module = importlib.import_module(self.spec.owner_module)
            handler = getattr(module, self.spec.handler_name, None)

        if not callable(handler):
            raise ValueError(
                f"handler not available for {self.spec.name}: "
                f"{self.spec.owner_module}:{self.spec.handler_name}"
            )
        return handler

    def install(
        self,
        subparsers: argparse._SubParsersAction,
        handler_namespace: Mapping[str, Any] | None = None,
    ) -> None:
        handler = self.resolve_handler(handler_namespace)
        parser = subparsers.add_parser(self.spec.name, help=self.spec.help)
        for argument in self.arguments:
            parser.add_argument(*argument.flags, **dict(argument.kwargs))
        parser.set_defaults(func=handler)


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, RegisteredCommand] = {}

    def add(self, command: RegisteredCommand) -> None:
        command.spec.validate()
        if command.spec.name in self._commands:
            raise ValueError(f"duplicate command registration: {command.spec.name}")
        self._commands[command.spec.name] = command

    def extend(self, commands: Iterable[RegisteredCommand]) -> None:
        for command in commands:
            self.add(command)

    def install(
        self,
        subparsers: argparse._SubParsersAction,
        handler_namespace: Mapping[str, Any] | None = None,
    ) -> None:
        for command in self._commands.values():
            command.install(subparsers, handler_namespace)

    @property
    def commands(self) -> tuple[RegisteredCommand, ...]:
        return tuple(self._commands.values())


def _bootstrap_commands() -> tuple[RegisteredCommand, ...]:
    from .authoring_commands import COMMANDS as AUTHORING_COMMANDS
    from .diagnostic_commands import COMMANDS as DIAGNOSTIC_COMMANDS
    from .diagnostic_reporting_commands import COMMANDS as DIAGNOSTIC_REPORTING_COMMANDS
    from .product_commands import COMMANDS as PRODUCT_COMMANDS

    by_name = {
        command.spec.name: command
        for command in (*PRODUCT_COMMANDS, *AUTHORING_COMMANDS, *DIAGNOSTIC_COMMANDS, *DIAGNOSTIC_REPORTING_COMMANDS)
    }
    # Preserve historical front-door help order. Ordering is presentation only;
    # category, authority and handler ownership live in CommandSpec.
    order = (
        "version",
        "create-demo",
        "validate",
        "compile",
        "run",
        "specs",
        "architecture-guard",
        "runtime-contract",
        # M2 responsibility migration: all remaining PRODUCT/AUTHORING/DIAGNOSTIC
        # commands leave direct main.py registration together. Their placement
        # after the stable front-door slice is presentation-only.
        "project-bundle",
        "qt-shell",
        "watcher-monitor-report",
        "resource-audit",
        "debug-run",
        # M4 legacy-containment closure: these were misclassified historical
        # diagnostic/reporting commands. They now have normal registry ownership
        # outside root main.py instead of remaining in the ambiguous legacy bucket.
        "window-foreground-probe",
        "project-diagnostics-tangible-roadmap-panel",
        "debug-snapshot-privacy-export-consent-envelope",
        "native-capturehost-launch-config-skeleton",
        "native-capturehost-frame-metadata-envelope",
        "local-regression-timing-summary",
        "debug-coverage",
        "debug-artifacts",
        "run-report",
        "debug-surface-summary",
        "ui-debug-surface",
    )
    if set(by_name) != set(order):
        raise ValueError("bootstrap command registry/order drift")
    return tuple(by_name[name] for name in order)



def register_bootstrap_commands(
    subparsers: argparse._SubParsersAction,
    *,
    handler_namespace: Mapping[str, Any] | None = None,
) -> tuple[str, ...]:
    registry = CommandRegistry()
    registry.extend(_bootstrap_commands())
    registry.install(subparsers, handler_namespace)
    return tuple(command.spec.name for command in registry.commands)


def bootstrap_command_specs() -> tuple[CommandSpec, ...]:
    return tuple(command.spec for command in _bootstrap_commands())


__all__ = [
    "ArgumentSpec",
    "RegisteredCommand",
    "CommandRegistry",
    "bootstrap_command_specs",
    "register_bootstrap_commands",
]
