from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class CommandCategory(str, Enum):
    PRODUCT = "PRODUCT"
    AUTHORING = "AUTHORING"
    DIAGNOSTIC = "DIAGNOSTIC"
    VALIDATION = "VALIDATION"
    BENCHMARK = "BENCHMARK"
    LEGACY = "LEGACY"


class RegistrationMode(str, Enum):
    REGISTRY = "REGISTRY"
    MAIN_TOOLING = "MAIN_TOOLING"
    TOOLING_CATALOG = "TOOLING_CATALOG"
    MAIN_LEGACY = "MAIN_LEGACY"


_ALLOWED_AUTHORITY_CLASSES = {
    "CANONICAL_PRODUCT",
    "NO_RUNTIME_AUTHORITY",
    "READ_ONLY_OR_REPORTING",
    "NON_PRODUCT_TOOLING",
    "SUPERVISED_NON_PRODUCT_TOOLING",
}


@dataclass(frozen=True, slots=True)
class CommandSpec:
    name: str
    handler_name: str
    category: CommandCategory
    authority_class: str
    product_capability_source: bool = False
    canonical_execution_required: bool = False
    requires_supervision: bool = False
    may_issue_physical_input: bool = False
    registration_mode: RegistrationMode = RegistrationMode.MAIN_LEGACY
    owner_module: str = "main.py"
    registration_owner: str = ""
    deprecated: bool = False
    help: str = ""

    def validate(self) -> None:
        if not self.name or self.name.strip() != self.name:
            raise ValueError("command name must be non-empty and trimmed")
        if not self.handler_name:
            raise ValueError(f"handler missing for command {self.name}")
        if self.authority_class not in _ALLOWED_AUTHORITY_CLASSES:
            raise ValueError(f"invalid authority class for {self.name}: {self.authority_class}")
        if self.category == CommandCategory.PRODUCT:
            if not self.product_capability_source:
                raise ValueError(f"PRODUCT command must be an explicit capability source: {self.name}")
            if self.authority_class != "CANONICAL_PRODUCT":
                raise ValueError(f"PRODUCT command must use canonical authority: {self.name}")
            if not self.canonical_execution_required:
                raise ValueError(f"PRODUCT command must require canonical execution: {self.name}")
        elif self.product_capability_source:
            raise ValueError(f"non-PRODUCT command cannot be capability source: {self.name}")
        if self.authority_class == "CANONICAL_PRODUCT" and self.category != CommandCategory.PRODUCT:
            raise ValueError(f"canonical product authority on non-PRODUCT command: {self.name}")
        if self.may_issue_physical_input and self.category in {CommandCategory.AUTHORING, CommandCategory.DIAGNOSTIC}:
            raise ValueError(f"authoring/diagnostic command may not own physical input: {self.name}")
        if self.registration_mode in {RegistrationMode.MAIN_TOOLING, RegistrationMode.TOOLING_CATALOG}:
            if self.category not in {CommandCategory.VALIDATION, CommandCategory.BENCHMARK}:
                raise ValueError(f"tooling registration is reserved for validation/benchmark commands: {self.name}")
            if self.product_capability_source or self.canonical_execution_required:
                raise ValueError(f"tooling command may not be product authority: {self.name}")
            if self.authority_class not in {"NON_PRODUCT_TOOLING", "SUPERVISED_NON_PRODUCT_TOOLING"}:
                raise ValueError(f"tooling command must use non-product authority: {self.name}")
            if self.may_issue_physical_input:
                if not self.requires_supervision:
                    raise ValueError(f"physical-input tooling must require supervision: {self.name}")
                if self.authority_class != "SUPERVISED_NON_PRODUCT_TOOLING":
                    raise ValueError(f"physical-input tooling must use supervised authority: {self.name}")
        if self.registration_mode == RegistrationMode.TOOLING_CATALOG:
            if self.registration_owner != "automation_studio.cli.tooling_parser_catalog":
                raise ValueError(f"TOOLING_CATALOG registration owner invalid: {self.name}")
            if self.owner_module == "main.py":
                raise ValueError(f"TOOLING_CATALOG handler may not remain owned by root main: {self.name}")

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "name": self.name,
            "handler_name": self.handler_name,
            "category": self.category.value,
            "authority_class": self.authority_class,
            "product_capability_source": self.product_capability_source,
            "canonical_execution_required": self.canonical_execution_required,
            "requires_supervision": self.requires_supervision,
            "may_issue_physical_input": self.may_issue_physical_input,
            "registration_mode": self.registration_mode.value,
            "owner_module": self.owner_module,
            "registration_owner": self.registration_owner or (self.owner_module if self.registration_mode == RegistrationMode.REGISTRY else ""),
            "deprecated": self.deprecated,
            "help": self.help,
        }

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "CommandSpec":
        spec = cls(
            name=str(payload.get("name", "")),
            handler_name=str(payload.get("handler_name", "")),
            category=CommandCategory(str(payload.get("category", ""))),
            authority_class=str(payload.get("authority_class", "")),
            product_capability_source=bool(payload.get("product_capability_source", False)),
            canonical_execution_required=bool(payload.get("canonical_execution_required", False)),
            requires_supervision=bool(payload.get("requires_supervision", False)),
            may_issue_physical_input=bool(payload.get("may_issue_physical_input", False)),
            registration_mode=RegistrationMode(str(payload.get("registration_mode", RegistrationMode.MAIN_LEGACY.value))),
            owner_module=str(payload.get("owner_module", "main.py")),
            registration_owner=str(
                payload.get(
                    "registration_owner",
                    payload.get("owner_module", "main.py")
                    if str(payload.get("registration_mode", RegistrationMode.MAIN_LEGACY.value)) == RegistrationMode.REGISTRY.value
                    else "",
                )
            ),
            deprecated=bool(payload.get("deprecated", False)),
            help=str(payload.get("help", "")),
        )
        spec.validate()
        return spec
