"""Development-only source/evidence map. Never an execution capability registry.

No scanned Python is imported. The one metadata adapter explicitly reuses the
canonical, in-memory NodeSpec catalog for this checkout only. It never creates
services, a host, a model, a plan, an observer, or an execution permission.
"""
from __future__ import annotations

import ast
from collections import defaultdict, deque
from collections import Counter
from fnmatch import fnmatchcase
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any

from .ast_index import _module_name, discover_audit_sources, read_python_tree
from .capability_map_semantics import ast_fingerprint, project_anchor, resolve_call_navigation, encode_source_index

SCHEMA = "koyori_development_capability_map_v1"
FORMAT_VERSION = 2
LEDGER = "docs/planning/KOYORI_PENDING_CLOSURE_LEDGER.md"
FIELD_ISSUES = "docs/planning/KOYORI_CEND_FIELD_ISSUES.md"
REFERENCES = (LEDGER, FIELD_ISSUES, "KOYORI_CAPABILITY_INVENTORY.md", "KOYORI_KEY_SOURCE_READING_INDEX.md")
DECLARATION_REFERENCES = ('automation_studio/cli/legacy_disposition.json', 'automation_studio/cli/command_manifest.json')
DEFAULT_OUTPUT = "docs/generated/product_capability_map"
PRODUCT_ROOTS = {"automation_studio", "provider_workers", "integration_workers", "training_workers", "native"}
OUTPUT_FILES = {"source_index.json", "capability_graph.json", "impact.json", "index.html", "README.md", "map-manifest.json"}


def canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def digest(value: Any) -> str:
    return sha256(canonical_bytes(value)).hexdigest()


def _git(root: Path, *args: str) -> bytes | None:
    try:
        result = subprocess.run(["git", "-c", f"safe.directory={root.as_posix()}", *args],
                                cwd=root, capture_output=True, timeout=30, check=False)
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _role(path: str) -> str:
    first = path.split("/")[0]
    if first in {"tests", "tests_dev_harness"}:
        return "test"
    if first in PRODUCT_ROOTS:
        return "product_source"
    return "support_or_example_source"


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = _name(node.value)
        return left + "." + node.attr if left else node.attr
    return "<dynamic>"


class SourceFacts(ast.NodeVisitor):
    def __init__(self, path: str, *, calls: bool):
        self.path, self.include_calls = path, calls
        self.scope: list[str] = []
        self.scope_kinds: list[str] = []
        self.occurrences: dict[str, int] = defaultdict(int)
        self.definitions: list[dict] = []
        self.imports: list[dict] = []
        self.calls: list[dict] = []
        self.declarations: list[dict] = []
        self.local_bindings: dict[str, set] = defaultdict(set)
        self.special_calls: list[dict] = []
        self.control_depth = 0

    def visit_If(self, node):
        self.control_depth += 1
        self.generic_visit(node)
        self.control_depth -= 1

    visit_Try = visit_If
    visit_While = visit_If
    visit_Match = visit_If

    def visit_For(self, node):
        self.local_bindings['.'.join(self.scope)].update(n.id for n in ast.walk(node.target) if isinstance(n,ast.Name))
        self.visit_If(node)

    visit_AsyncFor = visit_For

    def visit_With(self, node):
        for item in node.items:
            if item.optional_vars:
                self.local_bindings['.'.join(self.scope)].update(n.id for n in ast.walk(item.optional_vars) if isinstance(n,ast.Name))
        self.visit_If(node)

    visit_AsyncWith = visit_With

    def visit_Lambda(self, node):
        self.scope.append('<lambda>@'+str(node.lineno));self.scope_kinds.append('function')
        self.local_bindings['.'.join(self.scope)].update(n.arg for n in ast.walk(node.args) if isinstance(n,ast.arg))
        self.generic_visit(node)
        self.scope_kinds.pop();self.scope.pop()

    def _symbol(self, node: ast.AST, name: str, kind: str) -> None:
        qualified = ".".join([*self.scope, name])
        self.occurrences[qualified] += 1
        occurrence = self.occurrences[qualified]
        self.definitions.append({"id": f"symbol:{self.path}:{qualified}#{occurrence}", "name": name,
                                 "qualified_name": qualified, "kind": kind,
                                 "line": node.lineno, "end_line": node.end_lineno,
                                 "occurrence": occurrence,
                                 "semantic_sha256": ast_fingerprint(node),
                                 'conditional': bool(self.control_depth),
                                 "public": not any(s.startswith("_") for s in [*self.scope, name])
                                 and "function" not in self.scope_kinds})

    def _definition(self, node: ast.AST, kind: str) -> None:
        name = getattr(node, "name")
        self._symbol(node, name, kind)
        self.scope.append(name)
        self.scope_kinds.append("class" if kind == "class" else "function")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.local_bindings['.'.join(self.scope)].update(a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg))
        self.generic_visit(node)
        self.scope_kinds.pop()
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._definition(node, "class")

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._definition(node, "function")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._definition(node, "async_function")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if "function" not in self.scope_kinds:
                self._symbol(node, alias.asname or alias.name.split(".")[0], "import_binding")
            self.imports.append({"module": alias.name, "symbol": None, "level": 0,
                                 "alias": alias.asname, "line": node.lineno, "scope": '.'.join(self.scope), 'conditional': bool(self.control_depth)})

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if "function" not in self.scope_kinds and alias.name != "*":
                self._symbol(node, alias.asname or alias.name, "import_binding")
            self.imports.append({"module": node.module or "", "symbol": alias.name,
                                 "level": node.level, "alias": alias.asname, "line": node.lineno, "scope": '.'.join(self.scope), 'conditional': bool(self.control_depth)})

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if self.scope_kinds and self.scope_kinds[-1] == 'function':
                self.local_bindings['.'.join(self.scope)].update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
            if "function" not in self.scope_kinds:
                for child in ast.walk(target):
                    if isinstance(child, ast.Name):
                        self._symbol(node, child.id, "assignment")
            if isinstance(target, ast.Name) and target.id.isupper():
                name = target.id
                if any(word in name for word in ("SCHEMA", "CONTRACT", "CAPABILITY", "RESOURCE_TYPE")):
                    value = node.value.value if isinstance(node.value, ast.Constant) else None
                    # Do not copy prompts, paths, secrets, or arbitrary literal contents.
                    literal_id = value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value) else None
                    self.declarations.append({"kind": "constant_declaration", "name": name,
                                              "line": node.lineno, "literal_id": literal_id})
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if self.scope_kinds and self.scope_kinds[-1] == 'function' and isinstance(node.target, ast.Name):
            self.local_bindings['.'.join(self.scope)].add(node.target.id)
        if "function" not in self.scope_kinds and isinstance(node.target, ast.Name):
            self._symbol(node, node.target.id, "annotated_assignment")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        expression = _name(node.func)
        if self.include_calls:
            self.calls.append({"expression": expression, "line": node.lineno,
                               "scope": ".".join(self.scope), "proof": "SYNTAX_ONLY_NOT_DISPATCH"})
            tail = expression.rsplit('.', 1)[-1]
            kind = ('POSSIBLE_QT_SIGNAL_SLOT_SYNTAX' if tail == 'connect' else
                    'REGISTRY_OR_PROVIDER_INJECTION_SYNTAX' if tail in {'register', 'register_handler', 'register_provider', 'register_channel'} else
                    'POSSIBLE_IPC_OR_INVOKE_SYNTAX' if tail in {'request', 'invoke_bounded', 'send_request'} else None)
            if kind:
                self.special_calls.append({'kind': kind, 'scope': '.'.join(self.scope), 'expression': expression,
                    'line': node.lineno, 'arguments': [_name(a) for a in node.args if isinstance(a, (ast.Name, ast.Attribute, ast.Lambda))],
                    'proof': 'SYNTAX_ONLY_TARGET_AND_RUNTIME_AUTHORITY_UNPROVEN'})
        if expression.rsplit(".", 1)[-1] in {"NodeSpec", "RuntimeMapping", "LearnedCapabilityManifest", "BlueprintV2Resource"}:
            ids = {}
            for item in node.keywords:
                if item.arg in {"key", "id", "spec_id", "capability_id", "resource_type", "op"}:
                    if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                        if re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", item.value.value):
                            ids[item.arg] = item.value.value
            self.declarations.append({"kind": "factory_declaration_site", "factory": expression,
                                      "line": node.lineno, "literal_ids": ids,
                                      "qualification": "NOT_AN_ACTIVE_REGISTRATION"})
        self.generic_visit(node)


def _document(root: Path, path: str) -> dict:
    try:
        raw = (root / path).read_bytes()
        lines = raw.decode("utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return {"path": path, "status": "UNAVAILABLE", "rows": [], "_lines": []}
    rows = []
    for number, line in enumerate(lines, 1):
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if cells and re.fullmatch(r"P0-\d\d[a-z]?|CEND-\d\d", cells[0]):
            rows.append({"id": cells[0], "line": number, "cells": cells})
    return {"path": path, "status": "READ", "sha256": sha256(raw).hexdigest(),
            "authority": "CURRENT_P0_STATUS" if path == LEDGER else "FIELD_OBSERVATIONS" if path == FIELD_ISSUES else 'FORMAL_DECLARATION_NOT_RUNTIME_AUTHORITY' if path in DECLARATION_REFERENCES else "HISTORICAL_REFERENCE_NOT_CURRENT_STATUS",
            "rows": rows, "_lines": lines}


def _evidence(document: dict, markers: list[str], *, radius: int = 10) -> dict:
    lines = document.get("_lines", [])
    for offset, line in enumerate(lines):
        if not markers or markers[0] not in line:
            continue
        start, end = max(0, offset - 2), min(len(lines), offset + radius + 1)
        text = "\n".join(lines[start:end])
        if all(marker in text for marker in markers):
            return {"path": document["path"], "line": offset + 1, "end_line": end,
                    "source_sha256": document.get("sha256"), "markers": markers,
                    "excerpt": text, "status": "REFERENCE_FOUND_NOT_REEXECUTED"}
    return {"path": document["path"], "markers": markers, "status": "REFERENCE_NOT_FOUND"}


CHAIN_CLASSES = frozenset({"INDEPENDENT_NO_RUNNER", "SOURCE_CONNECTED", "CONFIRMED_SCOPED_GAP", "UNKNOWN"})


def _resolved_review(spec, specs, trail=()):
    review = spec.get('chain_review', {})
    ref = review.get('reuse_review')
    if not ref:
        return review
    if ref in trail or ref not in specs:
        raise ValueError('INVALID_OR_CYCLIC_CHAIN_REVIEW_REFERENCE')
    original = _resolved_review(specs[ref], specs, (*trail, spec['id']))
    covered = any(step.get('path')==review.get('scope_path') and step.get('symbol')==review.get('scope_symbol') for step in original.get('steps', []))
    return {**original, 'classification': original.get('classification','UNKNOWN') if covered else 'UNKNOWN',
            'source_review_reference': ref, 'scope_symbol': review.get('scope_symbol'),
            'scope_coverage': 'EXACT_OPERATION_IN_REVIEW' if covered else 'OPERATION_NOT_IN_REFERENCED_REVIEW',
            'proof_limits': original.get('proof_limits','')+' 仅复用精确操作所在的源码路径；不继承父级实机或闭环资格。'}


def _project_chain_review(root: Path, review: dict, by_path: dict, text_cache: dict) -> dict:
    """Check pinned review anchors; never infer execution from a matching call."""
    result = dict(review)
    declared = review.get("classification", "UNKNOWN")
    if declared not in CHAIN_CLASSES:
        raise ValueError("UNKNOWN_CHAIN_AUDIT_CLASSIFICATION")
    steps = []
    for step in review.get("steps", []):
        steps.append(project_anchor(root, step, by_path.get(step['path']), text_cache, by_path))
    result.update(steps=steps, declared_classification=declared,
                  classification=declared if steps and all(s["source_check"] == "PINNED_STATEMENT_MATCHED" for s in steps) else "UNKNOWN",
                  qualification="SOURCE_REVIEW_ONLY_NOT_OBSERVED_RUNTIME_OR_ACCEPTANCE",
                  current_runtime_invoked=False)
    return result


def _blueprint_declarations(data: bytes, path: str) -> tuple[dict, list[dict]]:
    try:
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("object required")
        exports = value.get("project_capability_exports", [])
        if not isinstance(exports, list):
            exports = []
        capabilities = [{"kind": "blueprint_export", "capability_id": item.get("capability_id"),
                         "enabled_declared": item.get("enabled"), "validation": "JSON_DECLARATION_ONLY"}
                        for item in exports if isinstance(item, dict)]
        if path.endswith(".learned_capability_manifest.json"):
            capabilities.append({"kind": "learned_manifest", "capability_id": value.get("capability_id"),
                                 "validation": "NO_REVIEW_OR_INSTALLED_MEMBERSHIP_CHECK"})
        return {"status": "JSON_PARSED_NOT_ADMITTED", "node_count": len(value.get("nodes", [])),
                "resource_count": len(value.get("resources", []))}, capabilities
    except (ValueError, UnicodeError, TypeError):
        return {"status": "JSON_PARSE_FAILED"}, []


def _canonical_nodespec_catalog(root: Path) -> dict:
    if root != Path(__file__).resolve().parents[1]:
        return {"status": "NOT_EVALUATED_FOR_FOREIGN_TREE", "descriptors": []}
    # These are existing definition-only factories. No dynamic import of scanned
    # paths, service materialization, model loading, compilation, or dispatch.
    try:
        from automation_studio.nodes.builtin import default_registry
        from automation_studio.capability_discovery import build_capability_catalog_snapshot
        catalog = build_capability_catalog_snapshot(default_registry(), include_internal_nodes=True)
        return {"status": "CANONICAL_DEFINITION_METADATA_ONLY", "catalog_revision": catalog.catalog_revision,
                "adapter": "automation_studio.capability_discovery.build_capability_catalog_snapshot",
                "descriptors": [item.to_dict() for item in catalog.descriptors],
                "installed_skills_evaluated": False, "execution_authority": False}
    except Exception as exc:
        return {"status": "METADATA_ADAPTER_FAILED", "error_type": type(exc).__name__, "descriptors": []}


def _resolve_reference(ref: dict, by_path: dict) -> dict:
    result = dict(ref)
    record = by_path.get(ref["path"])
    if not record or record.get("status") != "AST_PARSED":
        return {**result, "status": "SOURCE_UNAVAILABLE"}
    name = ref.get("symbol")
    if not name:
        return {**result, "line": 1, "status": "FILE_ANCHOR_ONLY"}
    exact = [s for s in record["definitions"] if s["qualified_name"] == name]
    matches = exact  # No suffix/fuzzy identity recovery.
    if len(matches) == 1:
        return {**result, "line": matches[0]["line"], "qualified_name": matches[0]["qualified_name"], "status": "SYMBOL_LOCATED"}
    return {**result, "status": "AMBIGUOUS_SYMBOL" if matches else "SYMBOL_NOT_FOUND"}


def _historical_navigation(documents: dict, records: list[dict]) -> list[dict]:
    """Reuse historical source pointers without inheriting historical verdicts."""
    by_path = {r["path"]: r for r in records}
    by_name: dict[str, list[str]] = defaultdict(list)
    for path in by_path:
        by_name[Path(path).name].append(path)
    rows = []
    for document in documents.values():
        if document["path"] in {LEDGER, FIELD_ISSUES, *DECLARATION_REFERENCES}:
            continue
        for line, text in enumerate(document.get("_lines", []), 1):
            for pointer in sorted(set(re.findall(r"[A-Za-z_][A-Za-z0-9_./-]*\.py\b", text))):
                matches = [pointer] if pointer in by_path else by_name.get(pointer, []) if "/" not in pointer else []
                rows.append({"document": document["path"], "line": line, "pointer": pointer,
                             "current_paths": matches,
                             "status": "CURRENT_FILE_LOCATED" if len(matches) == 1 else "AMBIGUOUS" if matches else "NOT_LOCATED",
                             "qualification": "HISTORICAL_NAVIGATION_ONLY_NOT_CURRENT_STATE"})
    return rows


def _import_edges(records: list[dict]) -> tuple[list[dict], list[dict]]:
    modules = defaultdict(list)
    for record in records:
        if record.get('module') is not None and record.get('status') == 'AST_PARSED':
            modules[record['module']].append(record)
    roots = {name.split(".")[0] for name in modules if name}
    edges, unresolved = [], []
    for record in records:
        module = record.get("module", "")
        package = module if Path(record["path"]).stem == "__init__" else module.rpartition(".")[0]
        for item in record.get("imports", []):
            imported = item["module"]
            if item["level"]:
                parts = package.split(".") if package else []
                if item["level"] > len(parts):
                    unresolved.append({"path": record["path"], **item, "reason": "RELATIVE_IMPORT_OUT_OF_SCOPE"})
                    continue
                imported = ".".join(parts[:len(parts) - item["level"] + 1] + ([imported] if imported else []))
            submodule = imported + "." + item["symbol"] if item["symbol"] not in (None, "*") else ""
            targets = modules.get(submodule) or modules.get(imported)
            target = targets[0] if targets and len(targets) == 1 else None
            if targets and len(targets) != 1:
                unresolved.append({'path': record['path'], **item, 'reason': 'AMBIGUOUS_MODULE_IDENTITY'})
            elif target:
                edges.append({"from": record["id"], "to": target["id"], "kind": "static_import",
                              "line": item["line"], "proof": "AST_IMPORT_NOT_RUNTIME_CALL",
                              "import_module": item['module'], "import_alias": item['alias'],
                              "imported_symbol": item["symbol"]})
            else:
                unresolved.append({"path": record["path"], **item, "resolved_module_name": imported,
                                   "reason": "INTERNAL_TARGET_UNRESOLVED" if imported.split(".")[0] in roots else "EXTERNAL_IMPORT_NOT_INDEXED"})
    return sorted(edges, key=lambda e: (e["from"], e["to"], e["line"], e["imported_symbol"] or "")), unresolved


def build_capability_map(root: Path, *, annotations: dict | None = None,
                         excluded_paths: tuple[str, ...] = ()) -> tuple[dict, dict]:
    root = root.resolve()
    if annotations is None:
        annotations = json.loads(Path(__file__).with_name("capability_map_annotations.json").read_text(encoding="utf-8"))
    tracked_raw = _git(root, "ls-files", "-z")
    tracked = set((tracked_raw or b"").decode("utf-8").split("\0"))
    dirty = set()
    for args in (("diff", "--name-only", "-z"), ("diff", "--cached", "--name-only", "-z")):
        dirty.update((_git(root, *args) or b"").decode("utf-8").split("\0"))
    exclusions = tuple(sorted({DEFAULT_OUTPUT, *excluded_paths}))
    candidates, excluded = discover_audit_sources(root, excluded_paths=exclusions)
    # Declared output exclusions must not change after the first generation.
    excluded_map = {row["path"]: row for row in excluded}
    for path in exclusions:
        excluded_map[path] = {"path": path, "reason": "GENERATED_OUTPUT", "descendant_count": None}
    records = []
    for path in candidates:
        relative = path.relative_to(root).as_posix()
        record = {"id": "file:" + relative, "path": relative, "role": _role(relative),
                  "tracked": relative in tracked, "worktree_modified": relative in dirty,
                  "definitions": [], "symbols": [], "imports": [], "call_sites": [], "declarations": []}
        if path.suffix in {".py", ".pyi"}:
            data, tree, failure = read_python_tree(path)
            record.update(module=_module_name(root, path), status="AST_PARSE_FAILED" if failure else "AST_PARSED")
            if failure:
                record["failure"] = failure
            else:
                visitor = SourceFacts(relative, calls=record["role"] != "test")
                visitor.visit(tree)
                record.update(definitions=visitor.definitions, symbols=[s["id"] for s in visitor.definitions if s["public"]],
                              imports=visitor.imports,
                              call_sites=[[c["scope"], c["expression"], c["line"]] for c in visitor.calls],
                              local_bindings={key: sorted(value) for key, value in sorted(visitor.local_bindings.items())},
                              special_calls=visitor.special_calls,
                              declarations=visitor.declarations)
        else:
            try:
                data = path.read_bytes()
                if path.name.endswith((".blueprint_v2.json", ".learned_capability_manifest.json")):
                    details, declarations = _blueprint_declarations(data, relative)
                    record.update(status=details["status"], definition_summary=details, declarations=declarations)
                else:
                    record.update(status="FILE_ONLY_NON_PYTHON_PARSER_UNAVAILABLE")
            except OSError as exc:
                data = b""
                record.update(status="READ_FAILED", failure={"error_type": type(exc).__name__})
        record.update(sha256=sha256(data).hexdigest(), byte_size=len(data))
        record["name_caution"] = bool(re.search(r"candidate|dryrun|dry_run|audit|planning|report|historical", path.stem))
        records.append(record)
    documents = {path: _document(root, path) for path in (*REFERENCES, *DECLARATION_REFERENCES)}
    ledger_rows = {row["id"]: row for row in documents[LEDGER]["rows"]}
    issue_rows = {row["id"]: row for row in documents[FIELD_ISSUES]["rows"]}
    by_path = {r["path"]: r for r in records}
    edges, unresolved = _import_edges(records)
    call_navigation, unresolved_calls = resolve_call_navigation(records, edges)
    features, membership = [], defaultdict(list)
    review_text_cache: dict[str, list[str]] = {}
    feature_ids = [item["id"] for item in annotations.get("features", [])]
    annotation_by_id = {item['id']: item for item in annotations.get('features', [])}
    if len(feature_ids) != len(set(feature_ids)):
        raise ValueError("DUPLICATE_AUDIT_FEATURE_ID")
    for spec in sorted(annotations.get("features", []), key=lambda s: s["id"]):
        members = sorted(r["path"] for r in records if r["role"] != "test" and
                         any(fnmatchcase(r["path"], pattern) for pattern in spec.get("sources", [])))
        for path in members:
            membership[path].append(spec["id"])
        tests = sorted(r["path"] for r in records if r["role"] == "test" and
                       any(fnmatchcase(r["path"], pattern) for pattern in spec.get("tests", [])))
        entries = [_resolve_reference(ref, by_path) for ref in spec.get("entries", [])]
        owners = [_resolve_reference(ref, by_path) for ref in spec.get("owners", [])]
        user_entries = [_resolve_reference(ref, by_path) for ref in spec.get("user_entries", [])]
        authority = []
        for key in spec.get("p0", []):
            row = ledger_rows.get(key)
            authority.append({"id": key, "path": LEDGER, "line": row["line"] if row else None,
                              "raw_status": row["cells"][1] if row else "UNKNOWN",
                              "remaining_scope": row["cells"][3] if row and len(row["cells"]) > 3 else "UNKNOWN"})
        evidence = [_evidence(documents[ref.get("path", LEDGER)], ref["markers"]) for ref in spec.get("evidence", [])]
        issues = [{"id": key, "path": FIELD_ISSUES, "line": issue_rows[key]["line"], "raw_cells": issue_rows[key]["cells"]}
                  for key in spec.get("issues", []) if key in issue_rows]
        feature = {"id": spec["id"], "domain": spec["domain"], "title": spec["title"],
                   "parent_id": spec.get('parent_id'), 'contract': spec.get('contract', {}),
                   'limitations': spec.get('limitations', ['UNKNOWN: no additional scope review recorded']),
                   'operation_entry': spec.get('operation_entry', 'UNKNOWN'),
                   "scope": spec.get("scope", ""), "entries": entries, "owners": owners,
                   "owner_qualification": "SOURCE_AUTHORITY_ANCHORS_NOT_NEW_OWNER_REGISTRATION",
                   "user_entries": user_entries, "files": members, "test_files": tests,
                   "authority_status": authority, "field_issues": issues, "evidence": evidence,
                   "states": {
                       "implementation": "SOURCE_ANCHORED" if entries and all(e["status"] == "SYMBOL_LOCATED" for e in entries) else "UNKNOWN_OR_INCOMPLETE_ANCHORS",
                       "wiring": "SOURCE_DECLARED_DEPENDENCIES_ONLY",
                       "tests": "TEST_SOURCE_REFERENCED_NOT_RERUN" if tests else "UNKNOWN",
                       "real_machine": "DOCUMENTED_REFERENCE_ONLY" if any(e["status"] == "REFERENCE_FOUND_NOT_REEXECUTED" for e in evidence) else "UNKNOWN",
                       "closure": "EXTERNAL_LEDGER_ONLY" if authority else "UNKNOWN",
                   }}
        feature["chain_review"] = _project_chain_review(root, _resolved_review(spec, annotation_by_id), by_path, review_text_cache)
        invalid_refs = [ref for ref in [*entries,*owners,*user_entries] if ref['status'] not in {'SYMBOL_LOCATED','FILE_ANCHOR_ONLY'}]
        if invalid_refs:
            feature['chain_review']['classification'] = 'UNKNOWN'
            feature['chain_review']['unresolved_references'] = invalid_refs
        if feature["chain_review"]["classification"] != "UNKNOWN":
            feature["states"]["wiring"] = (
                "SOURCE_REVIEWED_SCOPED_GAP" if feature["chain_review"]["classification"] == "CONFIRMED_SCOPED_GAP"
                else "SOURCE_REVIEWED_PATH_NOT_LIVE_ACCEPTANCE")
        features.append(feature)
        for dependency in spec.get("depends_on", []):
            edges.append({"from": spec["id"], "to": dependency, "kind": "product_dependency_declared",
                          "proof": "AUDIT_ANNOTATION_NOT_RUNTIME_PROOF",
                          "dependency_scope": spec.get("dependency_scopes", {}).get(dependency, "UNREVIEWED_EXPECTED_RELATION"),
                          'condition': spec.get('dependency_conditions', {}).get(dependency),
                          "source_anchors": entries, "target_missing": dependency not in feature_ids})
    runtime_edges = []
    for spec in annotations.get("recorded_runtime_relations", []):
        proof = _evidence(documents[LEDGER], spec["markers"])
        runtime_edges.append({"from": spec["from"], "to": spec["to"], "kind": "recorded_product_runtime_relation",
                              "scope": spec["scope"], "proof": proof,
                              "verified_scope": "REPORTED_RECEIPT_IN_CURRENT_LEDGER" if proof["status"] == "REFERENCE_FOUND_NOT_REEXECUTED" else "UNPROVEN",
                              "current_worktree_revalidated": False})
    edges.extend(runtime_edges)
    for record in records:
        record["feature_ids"] = sorted(membership.get(record["path"], []))
    failures = [{"path": r["path"], "status": r["status"], "failure": r.get("failure")}
                for r in records if r["status"] in {"AST_PARSE_FAILED", "READ_FAILED", "JSON_PARSE_FAILED"}]
    uncovered = [r["path"] for r in records if r["status"] == "FILE_ONLY_NON_PYTHON_PARSER_UNAVAILABLE"]
    unclassified = [r["path"] for r in records if r["role"] == "product_source" and not r["feature_ids"]]
    missing = [{"feature": f["id"], "reference": ref} for f in features
               for ref in [*f["entries"], *f["owners"], *f["user_entries"]] if ref["status"] != "SYMBOL_LOCATED"]
    open_dependencies = [{"feature": f["id"], **row} for f in features for row in f["authority_status"]
                         if not re.search(r"\bCLOSED\b", row["raw_status"])]
    coverage = {"candidate_files": len(records), "python_ast_parsed": sum(r["status"] == "AST_PARSED" for r in records),
                "public_symbols": sum(len(r["symbols"]) for r in records),
                "roles": {role: sum(r["role"] == role for r in records) for role in ("product_source", "test", "support_or_example_source")},
                "failures": failures, "non_python_ast_uncovered": uncovered,
                "excluded_ranges": sorted(excluded_map.values(), key=lambda r: r["path"]),
                "unclassified_product_files": unclassified, "missing_entry_or_owner_anchors": missing,
                "features_without_recorded_runtime_chain": sorted(f["id"] for f in features if not any(
                    e["verified_scope"] != "UNPROVEN" and f["id"] in (e["from"], e["to"]) for e in runtime_edges)),
                "open_authority_dependencies": open_dependencies,
                "call_analysis": "SYNTAX_ONLY_NON_TEST_PYTHON; no dynamic dispatch/type/Qt-slot/IPC proof",
                "public_symbol_analysis": "DECLARED_NAMES_AND_IMPORT_BINDINGS_WITHOUT_PRIVATE_PREFIX; dynamic exports and wildcard expansion UNKNOWN",
                "complete_runtime_coverage_claimed": False}
    coverage["product_chain_review"] = {
        "all_node_classifications": dict(sorted(Counter(f["chain_review"]["classification"] for f in features).items())),
        "without_recorded_runtime_reference_classifications": dict(sorted(Counter(
            f["chain_review"]["classification"] for f in features
            if f["id"] in coverage["features_without_recorded_runtime_chain"]).items())),
        "invalidated_source_anchors": [{"feature": f["id"], "anchor": step}
            for f in features for step in f["chain_review"]["steps"] if step["source_check"] != "PINNED_STATEMENT_MATCHED"],
        "qualification": "NO_RUNNER_REQUIREMENT_AND_SOURCE_CONNECTIVITY_ARE_NOT_LIVE_PASS",
    }
    doc_public = [{k: v for k, v in document.items() if k != "_lines"} for document in documents.values()]
    fingerprints = {r["path"]: r["sha256"] for r in records}
    fingerprints.update({d["path"]: d["sha256"] for d in doc_public if "sha256" in d})
    provenance = {"head": (_git(root, "rev-parse", "HEAD") or b"UNAVAILABLE").decode().strip(),
                  "branch": (_git(root, "branch", "--show-current") or b"UNAVAILABLE").decode().strip(),
                  "input_fingerprint": digest(fingerprints), "annotation_fingerprint": digest(annotations),
                  "basis": "CURRENT_WORKTREE_INCLUDING_DIRTY_AND_UNTRACKED_SOURCE",
                  "absolute_root_omitted": True, "wall_clock_omitted_for_determinism": True}
    index = {"schema": SCHEMA, 'format_version': FORMAT_VERSION, "kind": "source_index", "provenance": provenance, "coverage": coverage,
             "files": records, "documents": doc_public, "unresolved_imports": unresolved,
             "encoding": {"symbols": "IDs referencing same-file definitions; public=true",
                          'definition_semantic_sha256': 'AST without location attributes; not runtime qualification',
                          "call_site_columns": ["scope", "expression", "line"],
                          'call_reference_columns': ['scope','expression','line','target_path','target_symbol_id','proof_or_unknown_reason'],
                          "call_site_proof": "SYNTAX_ONLY_NOT_DISPATCH"},
             "declared_catalog": _canonical_nodespec_catalog(root), "input_fingerprints": fingerprints}
    catalog = index["declared_catalog"]
    # Connect the canonical definitions to their exact syntactic declaration
    # sites, not to an inferred active registration or execution permission.
    catalog["source_anchors"] = [{"descriptor_id": descriptor["descriptor_id"],
        "sites": [{"path": record["path"], "line": declaration["line"]}
                  for record in records if record["role"] == "product_source"
                  for declaration in record["declarations"]
                  if declaration.get("factory", "").rsplit(".", 1)[-1] == "NodeSpec" and
                  declaration.get("literal_ids", {}).get("spec_id") == descriptor["source_identity"]]}
        for descriptor in catalog.get("descriptors", [])]
    coverage["declaration_coverage"] = {
        "canonical_nodespec_descriptors": len(catalog.get("descriptors", [])),
        "nodespec_without_exact_literal_site": [a["descriptor_id"] for a in catalog["source_anchors"] if not a["sites"]],
        "saved_blueprint_declarations": sum(r["path"].endswith(".blueprint_v2.json") for r in records),
        "saved_learned_manifest_declarations": sum(r["path"].endswith(".learned_capability_manifest.json") for r in records),
        "installed_private_skill_catalog": "NOT_READ; declaration sites and contracts only",
    }
    historical_navigation = _historical_navigation(documents, records)
    index["historical_source_navigation"] = historical_navigation
    graph = {"schema": SCHEMA, 'format_version': FORMAT_VERSION, "kind": "audit_graph", "provenance": provenance, "coverage": coverage,
             "features": features, "edges": sorted(edges, key=canonical_bytes),
             "input_fingerprints": fingerprints,
             "file_features": {path: sorted(ids) for path, ids in sorted(membership.items())},
             'feature_annotation_fingerprints': {spec['id']: digest(spec) for spec in annotations.get('features', [])},
             "historical_source_navigation": historical_navigation,
             "chain_review_method": annotations.get("chain_review_method", {}),
             "shared_technical_dependencies": [{**item,
                 "source_review": {key: value for key, value in _project_chain_review(root,
                     {"classification": "UNKNOWN", "steps": item.get("steps", [])}, by_path, review_text_cache).items()
                     if key not in {"classification", "declared_classification"}},
                 "authority_status": [{"id": key, "path": LEDGER,
                     "line": ledger_rows[key]["line"] if key in ledger_rows else None,
                     "raw_status": ledger_rows[key]["cells"][1] if key in ledger_rows else "UNKNOWN"}
                     for key in item.get("p0", [])]}
                 for item in annotations.get("shared_technical_dependencies", [])],
             "authority": {"status": LEDGER, "field_issues": FIELD_ISSUES,
                           "runtime_authority": False, "registry_mutation": False,
                           "tests_executed_by_generation": False, "runtime_started": False}}
    graph['call_navigation'] = call_navigation
    graph['dynamic_navigation'] = {r['path']: r.get('special_calls', []) for r in records if r.get('special_calls')}
    graph['unresolved_calls_by_file'] = {r['path']: dict(sorted(Counter(row[5] for row in r.get('call_references', []) if row[3] is None).items()))
                                        for r in records if any(row[3] is None for row in r.get('call_references', []))}
    coverage['unresolved_call_reasons'] = unresolved_calls
    graph['symbol_navigation'] = {r['path']: [[d['qualified_name'], d['line'], d['kind'], d['semantic_sha256']]
        for d in r['definitions'] if d['kind'] in {'class', 'function', 'async_function'}]
        for r in records if r['role'] != 'test' and r.get('definitions')}
    # Unclassified files stay unclassified. Static adjacency is useful navigation
    # but cannot confer product ownership or runtime qualification.
    associations: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        if edge["kind"] == "static_import":
            a, b = edge["from"][5:], edge["to"][5:]
            associations[a].update(membership.get(b, []))
            associations[b].update(membership.get(a, []))
    graph["static_navigation_associations"] = {path: sorted(associations[path]) for path in unclassified if associations[path]}
    dependencies: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        if edge["kind"] == "product_dependency_declared" and edge.get("dependency_scope") not in {
            "OPTIONAL_BRANCH", "PROJECTION_ONLY", "EVIDENCE_CONSUMPTION", "ASSOCIATION_NOT_PREREQUISITE"}:
            dependencies[edge["from"]].add(edge["to"])
    by_id = {feature["id"]: feature for feature in features}
    open_paths = []
    for feature in features:
        pending = deque([[feature["id"]]])
        visited = set()
        while pending:
            chain = pending.popleft()
            current = chain[-1]
            if current in visited or current not in by_id:
                continue
            visited.add(current)
            for row in by_id[current]["authority_status"]:
                if not re.search(r"\bCLOSED\b", row["raw_status"]):
                    open_paths.append({"feature": feature["id"], "via": chain, "authority": row,
                                       "proof": "DECLARED_NAVIGATION_NOT_PROVEN_RUNTIME_BLOCK"})
            pending.extend([*chain, target] for target in sorted(dependencies[current]) if target not in visited)
    coverage["declared_open_dependency_paths"] = open_paths
    from .capability_map_maintenance import enrich_maintenance_map, read_existing_tooling_declarations
    index['tooling_declarations'] = read_existing_tooling_declarations(root)
    graph['tooling_declarations'] = index['tooling_declarations']
    enrich_maintenance_map(index, graph, annotations)
    return index, graph


def compare_maps(before: dict | None, after: dict) -> dict:
    if before is None:
        return {"basis": "NO_PREVIOUS_MAP_SUPPLIED", "changed_inputs": [], "affected_features": []}
    if before.get("schema") != SCHEMA or after.get("schema") != SCHEMA:
        raise ValueError("INCOMPATIBLE_AUDIT_MAP")
    old, new = before["input_fingerprints"], after["input_fingerprints"]
    changed = sorted(p for p in set(old) | set(new) if old.get(p) != new.get(p))
    reverse: dict[str, set[str]] = defaultdict(set)
    for graph in (before, after):
        for edge in graph["edges"]:
            if edge["kind"] == "static_import":
                reverse[edge["to"]].add(edge["from"])
    seen = {"file:" + path for path in changed}
    queue = deque(sorted(seen))
    while queue:
        for dependent in sorted(reverse.get(queue.popleft(), ())):
            if dependent not in seen:
                seen.add(dependent)
                queue.append(dependent)
    affected = set()
    for graph in (before, after):
        for path, ids in graph.get("file_features", {}).items():
            if "file:" + path in seen:
                affected.update(ids)
        for path, ids in graph.get('file_anchor_features', {}).items():
            if 'file:'+path in seen:
                affected.update(ids)
        if any(path in REFERENCES for path in changed):
            affected.update(f["id"] for f in graph["features"] if f["authority_status"] or f["evidence"])
    annotation_changed = before["provenance"]["annotation_fingerprint"] != after["provenance"]["annotation_fingerprint"]
    annotation_features = set()
    if annotation_changed:
        old_annotations = before.get('feature_annotation_fingerprints')
        new_annotations = after.get('feature_annotation_fingerprints')
        annotation_features = ({key for key in set(old_annotations)|set(new_annotations) if old_annotations.get(key)!=new_annotations.get(key)}
            if old_annotations is not None and new_annotations is not None else {f['id'] for graph in (before,after) for f in graph['features']})
        affected.update(annotation_features)
    # Annotated dependency propagation is explicitly potential, including optional
    # branches. It does not declare that any P0 runtime gate is now blocked.
    while True:
        extra = {e['from'] for graph in (before,after) for e in graph['edges'] if e['kind']=='product_dependency_declared' and e['to'] in affected} - affected
        if not extra: break
        affected.update(extra)
    def symbol_hashes(graph):
        result = defaultdict(list)
        for path, rows in graph.get('symbol_navigation', {}).items():
            for row in rows:result[path+'::'+row[0]].append(row[3])
        return dict(result)
    old_symbols, new_symbols = symbol_hashes(before), symbol_hashes(after)
    changed_symbols = (sorted(key for key in set(old_symbols)|set(new_symbols) if old_symbols.get(key)!=new_symbols.get(key))
                       if before.get('symbol_navigation') is not None else [])
    direct = sorted({fid for graph in (before, after) for path in changed for fid in graph.get('file_features', {}).get(path, [])})
    return {"basis": "CONTENT_HASH_AND_REVERSE_STATIC_IMPORT_POTENTIAL_IMPACT_NOT_RUNTIME_FAILURE",
            "changed_inputs": changed, "affected_files": sorted(s[5:] for s in seen if s.startswith("file:")),
            "affected_features": sorted(affected), "deleted_inputs": sorted(set(old) - set(new)),
            'added_inputs': sorted(set(new)-set(old)), 'direct_features': direct,
            'indirect_potential_features': sorted(affected-set(direct)),
            'changed_symbols': changed_symbols,
            'ambiguous_symbol_identities': sorted(key for key in set(old_symbols)|set(new_symbols) if len(old_symbols.get(key, []))>1 or len(new_symbols.get(key, []))>1),
            'annotation_changed_features': sorted(annotation_features),
            'symbol_comparison': 'EXACT_AST_FINGERPRINTS' if old_symbols else 'PREVIOUS_MAP_HAS_NO_SYMBOL_FINGERPRINTS',
            'invalidated_chain_anchors': after['coverage'].get('product_chain_review', {}).get('invalidated_source_anchors', []),
            "annotation_changed": annotation_changed}


def write_capability_map(root: Path, output: Path, *, annotations: dict | None = None,
                         previous: Path | None = None) -> dict:
    from .capability_map_view import render_html, render_readme
    if output.is_symlink():
        raise ValueError("UNSAFE_AUDIT_OUTPUT_LOCATION")
    root, output = root.resolve(), output.resolve()
    protected = {".git", "resident_state", "generated_blueprints", "assets", "config", "automation_studio",
                 "provider_workers", "integration_workers", "training_workers", "native", "tests", "tests_dev_harness"}
    if output == root or root.is_relative_to(output) or (output.is_relative_to(root) and
            any(part in protected for part in output.relative_to(root).parts)):
        raise ValueError("UNSAFE_AUDIT_OUTPUT_LOCATION")
    marker = output / "map-manifest.json"
    if output.exists() and any(output.iterdir()):
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("schema") != SCHEMA:
            raise ValueError("REFUSE_OVERWRITE_NON_MAP_DIRECTORY")
        if {p.name for p in output.iterdir()} - OUTPUT_FILES or any(p.is_symlink() for p in output.iterdir()):
            raise ValueError("UNEXPECTED_FILE_IN_MAP_DIRECTORY")
    before = json.loads(previous.read_text(encoding="utf-8")) if previous else None
    exclusions = (output.relative_to(root).as_posix(),) if output.is_relative_to(root) else ()
    index, graph = build_capability_map(root, annotations=annotations, excluded_paths=exclusions)
    impact = compare_maps(before, graph)
    prefix = os.path.relpath(root, output).replace("\\", "/")
    payloads = {"source_index.json": canonical_bytes(encode_source_index(index)), "capability_graph.json": canonical_bytes(graph),
                "impact.json": canonical_bytes(impact),
                "index.html": render_html(index, graph, impact, prefix).encode("utf-8"),
                "README.md": render_readme(index, graph, prefix).encode("utf-8")}
    payloads["map-manifest.json"] = canonical_bytes({"schema": SCHEMA, "generated_only": True,
        "files": {name: sha256(data).hexdigest() for name, data in sorted(payloads.items())}})
    output.mkdir(parents=True, exist_ok=True)
    for name, data in payloads.items():
        target = output / name
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
    return {"output": str(output), "coverage": index["coverage"], "features": len(graph["features"]),
            "catalog_status": index["declared_catalog"]["status"], "input_fingerprint": graph["provenance"]["input_fingerprint"]}
