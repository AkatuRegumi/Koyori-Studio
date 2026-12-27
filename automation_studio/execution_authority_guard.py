from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

EXECUTION_AUTHORITY_INVENTORY_SCHEMA = "execution_authority_inventory_v0_1"
EXECUTION_AUTHORITY_GUARD_CONTRACT = (
    "deny_by_default_whole_package_direct_runner_caller_inventory_"
    "one_canonical_product_bridge_explicit_non_product_surfaces_v0_1"
)
MANIFEST_RELATIVE_PATH = Path("automation_studio/execution_authority_manifest.json")
COMMAND_MANIFEST_RELATIVE_PATH = Path("automation_studio/execution_command_authority_manifest.json")
CANONICAL_CALLER = "automation_studio/blueprint_runtime_product.py"
ALLOWED_CLASSES = {
    "CANONICAL_PRODUCT",
    "TEST_ONLY",
    "VALIDATION_ONLY",
    "BENCHMARK_ONLY",
    "LEGACY_CLI",
    "EXAMPLE",
}
PRODUCT_AUTHORITY_PREFIXES = (
    "automation_studio/ui_qt/",
    "automation_studio/nodes/",
)
PRODUCT_AUTHORITY_FILES = {
    "automation_studio/canonical_application_run_service.py",
    "automation_studio/canonical_product_run_service.py",
    "automation_studio/resident_product_process.py",
    "automation_studio/resident_request_inbox.py",
    "automation_studio/resident_local_control.py",
}


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _direct_runner_call_sites(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    tree = ast.parse(text, filename=str(path))
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    sites: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_name(node) != "run_minimal_runtime_plan":
            continue
        symbol = "<module>"
        current: ast.AST | None = node
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbol = current.name
                break
            current = parents.get(current)
        sites.append({"line": int(node.lineno), "symbol": symbol})
    return sorted(sites, key=lambda item: int(item["line"]))


def _module_name(relative: str) -> str:
    path = Path(relative).with_suffix("")
    parts = list(path.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _main_import_modules(root: Path) -> set[str]:
    main = root / "main.py"
    if not main.is_file():
        return set()
    tree = ast.parse(main.read_text(encoding="utf-8", errors="ignore"), filename=str(main))
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("automation_studio"):
            result.add(node.module)
        elif isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names if alias.name.startswith("automation_studio"))
    return result


def _load_manifest(root: Path) -> dict[str, Any]:
    path = root / MANIFEST_RELATIVE_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "execution_authority_manifest_v0_1":
        raise ValueError("execution authority manifest schema mismatch")
    return data




def _load_command_manifest(root: Path) -> dict[str, Any]:
    path = root / COMMAND_MANIFEST_RELATIVE_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "execution_command_authority_manifest_v0_1":
        raise ValueError("execution command authority manifest schema mismatch")
    return data


from functools import lru_cache


@lru_cache(maxsize=32)
def _cached_parser_registration_map(
    path_str: str,
    mtime_ns: int,
    size: int,
    handler_lookup_wrapper: str | None,
) -> dict[str, str]:
    path = Path(path_str)
    tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"), filename=path_str)
    registered: dict[str, str] = {}
    for fn in [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        parser_vars: dict[str, str] = {}
        for stmt in fn.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Attribute)
                and stmt.value.func.attr == "add_parser"
                and stmt.value.args
                and isinstance(stmt.value.args[0], ast.Constant)
                and isinstance(stmt.value.args[0].value, str)
            ):
                parser_vars[stmt.targets[0].id] = stmt.value.args[0].value
                continue
            if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
                continue
            call = stmt.value
            if not (
                isinstance(call.func, ast.Attribute)
                and call.func.attr == "set_defaults"
                and isinstance(call.func.value, ast.Name)
            ):
                continue
            command = parser_vars.get(call.func.value.id)
            if not command:
                continue
            for kw in call.keywords:
                if kw.arg != "func":
                    continue
                if isinstance(kw.value, ast.Name):
                    registered[command] = kw.value.id
                elif (
                    handler_lookup_wrapper
                    and isinstance(kw.value, ast.Call)
                    and isinstance(kw.value.func, ast.Name)
                    and kw.value.func.id == handler_lookup_wrapper
                    and len(kw.value.args) == 1
                    and isinstance(kw.value.args[0], ast.Constant)
                    and isinstance(kw.value.args[0].value, str)
                ):
                    registered[command] = kw.value.args[0].value
    return registered


def _parser_registration_map(path: Path, *, handler_lookup_wrapper: str | None = None) -> dict[str, str]:
    if not path.is_file():
        return {}
    st = path.stat()
    return dict(
        _cached_parser_registration_map(
            str(path.resolve()),
            int(st.st_mtime_ns),
            int(st.st_size),
            handler_lookup_wrapper,
        )
    )


def _handler_owner_path(root: Path, owner_module: str) -> Path:
    if owner_module == "main.py":
        return root / "main.py"
    return root / Path(*owner_module.split(".")).with_suffix(".py")


@lru_cache(maxsize=32)
def _cached_handler_module_facts(
    path_str: str,
    mtime_ns: int,
    size: int,
) -> tuple[dict[str, str], dict[str, frozenset[str]]]:
    path = Path(path_str)
    tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"), filename=path_str)
    imported_symbol_module: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                imported_symbol_module[alias.asname or alias.name] = node.module
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported_symbol_module[alias.asname or alias.name.split(".")[0]] = alias.name
    function_calls: dict[str, frozenset[str]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function_calls[node.name] = frozenset(
                _call_name(call) for call in ast.walk(node) if isinstance(call, ast.Call)
            )
    return imported_symbol_module, function_calls


def _main_cli_authority_facts(root: Path, direct_module_classes: dict[str, str]) -> dict[str, Any]:
    main = root / "main.py"
    if not main.is_file():
        return {"registered_command_count": 0, "runner_reachable_commands": [], "errors": ["MAIN_PY_MISSING"]}

    from automation_studio.cli.command_registry import bootstrap_command_specs

    registered = _parser_registration_map(main)
    main_direct_count = len(registered)
    registry_specs = bootstrap_command_specs()
    overlap = set(registered) & {spec.name for spec in registry_specs}
    errors = [f"DUPLICATE_MAIN_AND_REGISTRY_REGISTRATION:{name}" for name in sorted(overlap)]
    owner_by_command: dict[str, str] = {}
    for spec in registry_specs:
        registered[spec.name] = spec.handler_name
        owner_by_command[spec.name] = spec.owner_module

    module_cache: dict[str, tuple[dict[str, str], dict[str, frozenset[str]]]] = {}
    runner_reachable: list[dict[str, Any]] = []
    for command, handler in sorted(registered.items()):
        owner_module = owner_by_command.get(command, "")
        if not owner_module:
            errors.append(f"CLI_HANDLER_OWNER_UNDECLARED:{command}")
            continue
        owner_path = _handler_owner_path(root, owner_module)
        if not owner_path.is_file():
            errors.append(f"CLI_HANDLER_OWNER_MODULE_MISSING:{command}:{owner_module}")
            continue
        if owner_module not in module_cache:
            st = owner_path.stat()
            module_cache[owner_module] = _cached_handler_module_facts(
                str(owner_path.resolve()),
                int(st.st_mtime_ns),
                int(st.st_size),
            )
        imported_symbol_module, function_calls = module_cache[owner_module]
        called_names = function_calls.get(handler)
        if called_names is None:
            errors.append(f"CLI_REGISTRY_HANDLER_MISSING:{command}:{owner_module}:{handler}")
            continue
        modules = sorted(
            {
                imported_symbol_module[name]
                for name in called_names
                if imported_symbol_module.get(name) in direct_module_classes
                and direct_module_classes[imported_symbol_module[name]] != "CANONICAL_PRODUCT"
            }
        )
        if modules:
            runner_reachable.append(
                {
                    "command": command,
                    "handler": handler,
                    "handler_owner": owner_module,
                    "direct_runner_module_dependencies": modules,
                }
            )
    return {
        "registered_command_count": len(registered),
        "registered_commands": registered,
        "runner_reachable_commands": runner_reachable,
        "registration_surfaces": {
            "main_direct": main_direct_count,
            "registry": len(registry_specs),
        },
        "handler_owner_modules": sorted(module_cache),
        "source_location_is_not_authority": True,
        "errors": errors,
    }

def _source_facts(path: Path, relative: str, main_imports: set[str]) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    return {
        "entrypoint": "module_main_guard" if ("if __name__ == \"__main__\"" in text or "if __name__ == '__main__'" in text) else "imported_symbol",
        "reachable_from_main_cli": _module_name(relative) in main_imports,
        "issues_physical_input": any(
            token in text
            for token in (
                "pyautogui.",
                "SendInput",
                "dispatch_controlled_real_click(",
                "InputService(",
            )
        ),
        "constructs_runtime_plan_directly": any(
            token in text
            for token in (
                "RuntimePlan(",
                "RuntimeNode(",
                "compile_blueprint_v2_to_runtime_plan(",
            )
        ),
        "saved_blueprint_reachable": any(
            token in text
            for token in (
                "load_blueprint_v2(",
                "compile_blueprint_v2_to_runtime_plan(",
                ".blueprint_v2.json",
            )
        ),
        "canonical_service_reachable": any(
            token in text
            for token in (
                "canonical_application_run_service",
                "run_canonical_application(",
                "run_canonical_product(",
            )
        ),
    }


def build_execution_authority_inventory(root: str | Path) -> dict[str, Any]:
    root = Path(root)
    manifest = _load_manifest(root)
    manifest_entries = {str(item.get("path", "")): dict(item) for item in manifest.get("entries", [])}
    main_imports = _main_import_modules(root)
    callers: list[dict[str, Any]] = []
    errors: list[str] = []

    for path in sorted((root / "automation_studio").rglob("*.py")):
        # Fast prefilter: the repository contains more than a thousand Python
        # files, while only a small historical subset mentions the Runner
        # symbol. Avoid reparsing the full source tree a second time after the
        # main architecture guard has already done so.
        preview = path.read_text(encoding="utf-8", errors="ignore")
        if "run_minimal_runtime_plan" not in preview:
            continue
        sites = _direct_runner_call_sites(path)
        if not sites:
            continue
        relative = path.relative_to(root).as_posix()
        declared = manifest_entries.get(relative)
        facts = _source_facts(path, relative, main_imports)
        record = {
            "path": relative,
            "symbols": sites,
            "call_count": len(sites),
            **facts,
            "classification": str((declared or {}).get("classification", "UNKNOWN")),
            "reason": str((declared or {}).get("reason", "")),
            "product_capability_source": bool((declared or {}).get("product_capability_source", False)),
            "approved_direct_runner_caller": bool((declared or {}).get("approved_direct_runner_caller", False)),
        }
        callers.append(record)
        if declared is None:
            errors.append(f"UNDECLARED_DIRECT_RUNNER_CALLER:{relative}")
            continue
        if record["classification"] not in ALLOWED_CLASSES:
            errors.append(f"INVALID_RUNNER_CALLER_CLASS:{relative}:{record['classification']}")
        if not record["approved_direct_runner_caller"]:
            errors.append(f"DIRECT_RUNNER_CALLER_NOT_APPROVED:{relative}")

    actual_paths = {str(item["path"]) for item in callers}
    declared_paths = set(manifest_entries)
    for stale in sorted(declared_paths - actual_paths):
        errors.append(f"STALE_RUNNER_CALLER_MANIFEST_ENTRY:{stale}")

    canonical = [item for item in callers if item["classification"] == "CANONICAL_PRODUCT"]
    if len(canonical) != 1 or canonical[0]["path"] != CANONICAL_CALLER:
        errors.append("CANONICAL_PRODUCT_RUNNER_CALLER_NOT_UNIQUE")
    elif int(canonical[0]["call_count"]) != 1:
        errors.append("CANONICAL_PRODUCT_RUNNER_CALL_COUNT_NOT_ONE")

    for item in callers:
        if item["path"] == CANONICAL_CALLER:
            if not item["product_capability_source"]:
                errors.append("CANONICAL_PRODUCT_CALLER_NOT_PRODUCT_AUTHORITY")
        elif item["product_capability_source"]:
            errors.append(f"NONCANONICAL_PRODUCT_AUTHORITY_FORBIDDEN:{item['path']}")

    # Product/Resident/UI authority surfaces may never become direct Runner callers.
    for item in callers:
        relative = str(item["path"])
        if relative in PRODUCT_AUTHORITY_FILES or relative.startswith(PRODUCT_AUTHORITY_PREFIXES):
            if relative != CANONICAL_CALLER:
                errors.append(f"PRODUCT_SURFACE_DIRECT_RUNNER_FORBIDDEN:{relative}")

    main_path = root / "main.py"
    if main_path.is_file():
        main_text = main_path.read_text(encoding="utf-8", errors="ignore")
        main_tree = ast.parse(main_text, filename=str(main_path))
        if any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "cmd_run"
            for node in main_tree.body
        ):
            errors.append("PRODUCT_CMD_RUN_MUST_NOT_RETURN_TO_MAIN")
        if "register_bootstrap_commands(" not in main_text:
            errors.append("MAIN_PRODUCT_COMMAND_REGISTRY_NOT_INSTALLED")

        product_handler_path = root / "automation_studio" / "cli" / "product_commands.py"
        if not product_handler_path.is_file():
            errors.append("REGISTRY_PRODUCT_COMMAND_MODULE_MISSING")
        else:
            product_tree = ast.parse(
                product_handler_path.read_text(encoding="utf-8", errors="ignore"),
                filename=str(product_handler_path),
            )
            cmd_run_nodes = [
                node
                for node in product_tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "cmd_run"
            ]
            if len(cmd_run_nodes) != 1:
                errors.append("REGISTRY_PRODUCT_CMD_RUN_NOT_UNIQUE")
            else:
                calls = [_call_name(node) for node in ast.walk(cmd_run_nodes[0]) if isinstance(node, ast.Call)]
                if calls.count("run_canonical_application") != 1:
                    errors.append("REGISTRY_PRODUCT_CMD_RUN_NOT_CANONICAL")
                if "run_minimal_runtime_plan" in calls:
                    errors.append("REGISTRY_PRODUCT_CMD_RUN_DIRECT_RUNNER_FORBIDDEN")

    # The main CLI retains historical and validation commands for compatibility,
    # but those commands are not product capability sources. Lock the current
    # Runner-reachable command surface in a separate machine-readable manifest.
    command_manifest = _load_command_manifest(root)
    command_entries = {str(item.get("command", "")): dict(item) for item in command_manifest.get("entries", [])}
    direct_module_classes = {_module_name(str(item["path"])): str(item["classification"]) for item in callers}
    cli_facts = _main_cli_authority_facts(root, direct_module_classes)
    errors.extend(str(item) for item in cli_facts.get("errors", []))
    actual_runner_commands = {str(item["command"]): item for item in cli_facts.get("runner_reachable_commands", [])}
    required_commands = {"run", *actual_runner_commands}
    declared_commands = set(command_entries)
    for missing in sorted(required_commands - declared_commands):
        errors.append(f"UNDECLARED_RUNNER_REACHABLE_MAIN_COMMAND:{missing}")
    for stale in sorted(declared_commands - required_commands):
        errors.append(f"STALE_EXECUTION_COMMAND_MANIFEST_ENTRY:{stale}")
    run_entry = command_entries.get("run", {})
    if (
        str(run_entry.get("classification", "")) != "PRODUCT"
        or not bool(run_entry.get("product_capability_source", False))
        or str(run_entry.get("runner_authority_route", "")) != "CANONICAL_APPLICATION_SERVICE"
    ):
        errors.append("MAIN_RUN_COMMAND_AUTHORITY_MANIFEST_INVALID")
    for command, facts in sorted(actual_runner_commands.items()):
        entry = command_entries.get(command, {})
        if bool(entry.get("product_capability_source", False)) or str(entry.get("classification", "")) == "PRODUCT":
            errors.append(f"HISTORICAL_RUNNER_COMMAND_PRODUCT_AUTHORITY_FORBIDDEN:{command}")
        declared_modules = sorted(str(item) for item in entry.get("direct_runner_module_dependencies", []))
        if declared_modules != sorted(str(item) for item in facts.get("direct_runner_module_dependencies", [])):
            errors.append(f"EXECUTION_COMMAND_MODULE_REACHABILITY_DRIFT:{command}")

    class_counts: dict[str, int] = {}
    for item in callers:
        cls = str(item["classification"])
        class_counts[cls] = class_counts.get(cls, 0) + 1

    return {
        "schema": EXECUTION_AUTHORITY_INVENTORY_SCHEMA,
        "contract": EXECUTION_AUTHORITY_GUARD_CONTRACT,
        "ok": not errors,
        "canonical_product_runner_caller": CANONICAL_CALLER,
        "direct_runner_caller_count": len(callers),
        "direct_runner_call_count": sum(int(item["call_count"]) for item in callers),
        "classification_counts": dict(sorted(class_counts.items())),
        "callers": callers,
        "errors": errors,
        "deny_by_default": True,
        "new_undeclared_caller_fails": True,
        "legacy_validation_surfaces_are_product_capability_source": False,
        "main_registered_command_count": int(cli_facts.get("registered_command_count", 0)),
        "main_runner_reachable_non_product_command_count": len(actual_runner_commands),
        "execution_command_manifest_entry_count": len(command_entries),
        "historical_main_commands_isolated": all(
            not bool(command_entries.get(command, {}).get("product_capability_source", False))
            and str(command_entries.get(command, {}).get("classification", "")) != "PRODUCT"
            for command in actual_runner_commands
        ),
    }


def write_execution_authority_inventory(root: str | Path, output_path: str | Path) -> dict[str, Any]:
    payload = build_execution_authority_inventory(root)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


__all__ = [
    "EXECUTION_AUTHORITY_INVENTORY_SCHEMA",
    "EXECUTION_AUTHORITY_GUARD_CONTRACT",
    "build_execution_authority_inventory",
    "write_execution_authority_inventory",
]
