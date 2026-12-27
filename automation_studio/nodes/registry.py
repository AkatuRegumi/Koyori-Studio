from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List

from .specs import NodeSpec


@dataclass
class NodeRegistry:
    _specs: Dict[str, NodeSpec] = field(default_factory=dict)

    def register(self, spec: NodeSpec) -> None:
        if spec.spec_id in self._specs:
            raise ValueError(f"duplicate NodeSpec: {spec.spec_id}")
        self._specs[spec.spec_id] = spec

    def get(self, spec_id: str) -> NodeSpec:
        try:
            return self._specs[spec_id]
        except KeyError as exc:
            raise KeyError(f"unknown NodeSpec: {spec_id}") from exc

    def has(self, spec_id: str) -> bool:
        return spec_id in self._specs

    def all(self) -> List[NodeSpec]:
        return sorted(self._specs.values(), key=lambda s: (s.category, s.label, s.spec_id))

    def authoring_all(self) -> List[NodeSpec]:
        return [spec for spec in self.all() if spec.authoring_visibility == "active"]

    def search(self, text: str) -> List[NodeSpec]:
        q = text.strip().lower()
        if not q:
            return self.all()
        result = []
        for spec in self._specs.values():
            haystack = " ".join([
                spec.spec_id,
                spec.label,
                spec.category,
                spec.description,
                " ".join(spec.capabilities),
                " ".join(spec.role_tags),
            ]).lower()
            if q in haystack:
                result.append(spec)
        return sorted(result, key=lambda s: (s.category, s.label, s.spec_id))

    def authoring_search(self, text: str) -> List[NodeSpec]:
        return [spec for spec in self.search(text) if spec.authoring_visibility == "active"]


def build_registry(specs: Iterable[NodeSpec]) -> NodeRegistry:
    reg = NodeRegistry()
    for spec in specs:
        reg.register(spec)
    return reg
