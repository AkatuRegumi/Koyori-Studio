"""B1 project-owned plan definitions. No agenda state or execution authority.

Content is kept in immutable revision files under task_plans/. PJF2 indexes the
current file/hash; PJF5 selects its asset ID; PJF3 checks the bytes on every load.
The index CAS publishes a revision. An unindexed file is never a selected plan.
"""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry, KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator, KoyoriProjectStableIdentity,
)
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.koyori_project_context import KoyoriProjectContextStore, ROLE_TASK_PLAN
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.learned_capability_semantic_contract import normalize_scene_state_predicate

TASK_PLAN_SCHEMA = "koyori_task_plan_v1"
COMPLETION_KINDS = ("ACTION_VERIFIED", "SCENE_PREDICATE", "ACTION_THEN_SCENE", "OBSERVATION_ONLY", "MANUAL_REVIEW")
MAX_PLAN_ITEMS = 128


class TaskPlanError(ValueError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value):
    return "sha256:" + sha256(_json(value).encode("utf-8")).hexdigest()


def _text(value, limit, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not empty and not value.strip()):
        raise TaskPlanError("TASK_PLAN_TEXT_INVALID")
    return value


def normalize_completion(value):
    if not isinstance(value, dict) or set(value) - {"kind", "predicate"} or value.get("kind") not in COMPLETION_KINDS:
        raise TaskPlanError("TASK_PLAN_COMPLETION_INVALID")
    kind = value["kind"]
    if kind in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"}:
        predicate = normalize_scene_state_predicate(value.get("predicate"))
        return {"kind": kind, "predicate": {k: getattr(predicate, k)
            for k in ("scene_path", "operator", "expected", "require_fresh", "scope")}}
    if "predicate" in value:
        raise TaskPlanError("TASK_PLAN_COMPLETION_PREDICATE_NOT_APPLICABLE")
    return {"kind": kind}


@dataclass(frozen=True)
class TaskPlanDefinition:
    """Detached JSON value, not a mutable task/session or completion receipt."""
    payload_json: str

    @property
    def payload(self):
        return json.loads(self.payload_json)

    @classmethod
    def from_dict(cls, value):
        d = json.loads(_json(value))
        keys = {"schema", "schema_version", "project_id", "plan_id", "revision", "goal", "items",
                "author", "approval", "saved_at_ms", "content_hash"}
        if not isinstance(d, dict) or set(d) != keys or d["schema"] != TASK_PLAN_SCHEMA or d["schema_version"] != 1:
            raise TaskPlanError("TASK_PLAN_SCHEMA_INVALID")
        if not re.fullmatch(r"kproj_[0-9a-f]{32}", d["project_id"]) or not re.fullmatch(r"plan_[0-9a-f]{32}", d["plan_id"]):
            raise TaskPlanError("TASK_PLAN_IDENTITY_INVALID")
        if type(d["revision"]) is not int or d["revision"] < 1 or type(d["saved_at_ms"]) is not int or d["saved_at_ms"] < 1:
            raise TaskPlanError("TASK_PLAN_REVISION_INVALID")
        if d["author"] != "USER" or d["approval"] != "DRAFT":
            raise TaskPlanError("TASK_PLAN_DEFINITION_ONLY_NO_EXECUTION_APPROVAL")
        goal = d["goal"]
        if not isinstance(goal, dict) or set(goal) != {"title", "description", "completion"}:
            raise TaskPlanError("TASK_PLAN_GOAL_INVALID")
        _text(goal["title"], 240); _text(goal["description"], 2000, empty=True)
        goal["completion"] = normalize_completion(goal["completion"])
        if not isinstance(d["items"], list) or len(d["items"]) > MAX_PLAN_ITEMS:
            raise TaskPlanError("TASK_PLAN_ITEM_BUDGET_EXCEEDED")
        by_id = {}
        for item in d["items"]:
            required = {"item_id", "kind", "parent_id", "title", "description", "dependencies", "completion"}
            if not isinstance(item, dict) or not required <= set(item) or set(item) - required - {"skill_binding", "parameters"}:
                raise TaskPlanError("TASK_PLAN_ITEM_FIELDS_INVALID")
            ref = item["item_id"]
            if not isinstance(ref, str) or not re.fullmatch(r"item_[0-9a-f]{32}", ref) or ref in by_id:
                raise TaskPlanError("TASK_PLAN_ITEM_ID_INVALID_OR_DUPLICATE")
            _text(item["title"], 240); _text(item["description"], 2000, empty=True)
            if item["kind"] not in {"MILESTONE", "SUBTASK"}:
                raise TaskPlanError("TASK_PLAN_ITEM_KIND_INVALID")
            deps = item["dependencies"]
            if not isinstance(deps, list) or any(not isinstance(v, str) for v in deps) or len(set(deps)) != len(deps):
                raise TaskPlanError("TASK_PLAN_DEPENDENCIES_INVALID")
            item["completion"] = normalize_completion(item["completion"])
            if "skill_binding" in item:
                binding = item["skill_binding"]
                if not isinstance(binding, dict) or set(binding) != {"capability_id", "revision"}:
                    raise TaskPlanError("TASK_PLAN_SKILL_BINDING_INVALID")
                for v in binding.values(): _text(v, 256)
            if "parameters" in item and not isinstance(item["parameters"], dict):
                raise TaskPlanError("TASK_PLAN_PARAMETERS_INVALID")
            by_id[ref] = item
        for item in by_id.values():
            parent = item["parent_id"]
            if (item["kind"] == "MILESTONE" and parent != "") or (item["kind"] == "SUBTASK" and
                    (parent not in by_id or by_id[parent]["kind"] != "MILESTONE")):
                raise TaskPlanError("TASK_PLAN_PARENT_INVALID")
            if any(ref not in by_id or ref == item["item_id"] for ref in item["dependencies"]):
                raise TaskPlanError("TASK_PLAN_DEPENDENCY_MISSING_OR_SELF")
        # Containment also waits for children in EC3. A child depending on its
        # ancestor therefore forms a cycle even if the explicit edges alone do not.
        visiting, visited = set(), set()
        def visit(ref):
            if ref in visiting: raise TaskPlanError("TASK_PLAN_DEPENDENCY_CYCLE")
            if ref in visited: return
            visiting.add(ref)
            for dep in by_id[ref]["dependencies"]: visit(dep)
            for child in by_id.values():
                if child["parent_id"] == ref: visit(child["item_id"])
            visiting.remove(ref); visited.add(ref)
        for ref in by_id: visit(ref)
        content = {k: v for k, v in d.items() if k != "content_hash"}
        if d["content_hash"] != _hash(content):
            raise TaskPlanError("TASK_PLAN_CONTENT_HASH_MISMATCH")
        return cls(_json(d))


def new_task_plan(project_id):
    return {"schema": TASK_PLAN_SCHEMA, "schema_version": 1, "project_id": project_id,
        "plan_id": "plan_" + uuid4().hex, "revision": 0,
        "goal": {"title": "新任务计划", "description": "", "completion": {"kind": "MANUAL_REVIEW"}},
        "items": [], "author": "USER", "approval": "DRAFT", "saved_at_ms": 0, "content_hash": ""}


def _normalized_definition(d):
    for row in (d["goal"], *d["items"]):
        row["completion"] = normalize_completion(row["completion"])
    d["content_hash"] = _hash({k: v for k, v in d.items() if k != "content_hash"})
    return TaskPlanDefinition.from_dict(d)


def validate_task_plan_draft(draft):
    """Apply the same definition contract before a candidate has a saved revision."""
    d = json.loads(_json(draft))
    d.update(revision=max(1, d["revision"]), saved_at_ms=max(1, d["saved_at_ms"]))
    _normalized_definition(d)


class ProjectTaskPlanService:
    """Plan content authoring; compose existing PJF2/3/5, never execute a plan."""
    def __init__(self, manifest_path):
        self.manifest = load_koyori_project_manifest(manifest_path)
        self.index = KoyoriProjectAssetIndexStore(self.manifest)
        self.context = KoyoriProjectContextStore(self.manifest)

    def plans(self):
        return tuple(a for a in self.index.load().index.assets if a.asset_kind == "task.plan")

    def load(self, asset_id):
        asset = next((a for a in self.plans() if a.asset_id == asset_id), None)
        if asset is None:
            raise TaskPlanError("TASK_PLAN_ASSET_NOT_INDEXED")
        resolution = KoyoriProjectAssetResolver(self.index).resolve_asset(asset_id)
        if resolution.status != "RESOLVED" or not resolution.exact_identity_verified:
            raise TaskPlanError("TASK_PLAN_RESOURCE_" + resolution.status)
        raw = Path(resolution.resolved_path).read_bytes()
        if "sha256:" + sha256(raw).hexdigest() != asset.fingerprint.get("sha256"):
            raise TaskPlanError("TASK_PLAN_FILE_FINGERPRINT_MISMATCH")
        plan = TaskPlanDefinition.from_dict(json.loads(raw))
        d = plan.payload
        if (asset.authority != TASK_PLAN_SCHEMA or d["project_id"] != self.manifest.manifest.project_id
                or dict(asset.stable_identity.identity) != {"project_id": d["project_id"], "plan_id": d["plan_id"]}):
            raise TaskPlanError("TASK_PLAN_PROJECT_OR_ASSET_IDENTITY_MISMATCH")
        return plan

    def selected(self):
        state = self.context.load()
        asset_id = state.selections.get(ROLE_TASK_PLAN)
        return self.load(asset_id) if asset_id else None

    def matching_plan(self, instruction):
        """An empty request explicitly opens the selected plan."""
        query = instruction.strip().casefold()
        if not query:
            return self.selected()
        matches = []
        for asset in self.plans():
            plan = self.load(asset.asset_id)
            data = plan.payload
            title = data["goal"]["title"].casefold()
            if title == query:
                return plan
            if (title in query or query in title or query in data["goal"]["description"].casefold()
                    or any(query in row["title"].casefold() for row in data["items"])):
                matches.append(plan)
        if len(matches) > 1:
            raise TaskPlanError("匹配到多个项目计划，请输入完整计划名。")
        return matches[0] if matches else None

    def select(self, asset_id, *, expected_context_revision):
        self.load(asset_id)
        return self.context.set_selection(ROLE_TASK_PLAN, asset_id, expected_revision=expected_context_revision)

    def save(self, draft, *, expected_revision, expected_content_hash):
        d = json.loads(_json(draft))
        if d["project_id"] != self.manifest.manifest.project_id:
            raise TaskPlanError("TASK_PLAN_PROJECT_MISMATCH")
        before = self.index.load().index
        asset_id = "task.plan." + d["plan_id"]
        previous = next((a for a in before.assets if a.asset_id == asset_id), None)
        current = self.load(asset_id).payload if previous else None
        if (expected_revision != (current["revision"] if current else 0)
                or expected_content_hash != (current["content_hash"] if current else "")
                or d["revision"] != expected_revision or d["content_hash"] != expected_content_hash):
            raise TaskPlanError("TASK_PLAN_REVISION_CONFLICT")
        d.update(revision=expected_revision + 1, saved_at_ms=int(time.time() * 1000))
        plan = _normalized_definition(d)
        raw = (plan.payload_json + "\n").encode("utf-8")
        # Unique immutable file: failed index CAS cannot overwrite a published revision.
        relative = Path("task_plans") / d["plan_id"] / f"r{d['revision']}-{uuid4().hex}.json"
        target = self.manifest.project_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        entry = KoyoriProjectAssetEntry(asset_id=asset_id, asset_kind="task.plan", ownership="internal",
            stable_identity=KoyoriProjectStableIdentity("task.plan", {"project_id": d["project_id"], "plan_id": d["plan_id"]}),
            locator=KoyoriProjectAssetLocator("internal", relative_path=relative.as_posix()),
            fingerprint={"sha256": "sha256:" + sha256(raw).hexdigest()}, authority=TASK_PLAN_SCHEMA,
            display_name=d["goal"]["title"])
        self.index.compare_and_swap_write(replace(before, index_revision=before.index_revision + 1,
            assets=tuple(entry if a.asset_id == asset_id else a for a in before.assets) + (() if previous else (entry,))),
            expected_revision=before.index_revision)
        return plan
