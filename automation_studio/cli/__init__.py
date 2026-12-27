from .command_spec import CommandSpec, CommandCategory, RegistrationMode
from .command_registry import bootstrap_command_specs, register_bootstrap_commands

__all__ = [
    "CommandSpec",
    "CommandCategory",
    "RegistrationMode",
    "bootstrap_command_specs",
    "register_bootstrap_commands",
]
