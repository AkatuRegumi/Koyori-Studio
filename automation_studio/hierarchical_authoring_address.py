from __future__ import annotations

"""Stable non-Qt identity for editing an object through a hierarchical view.

A parent GraphCanvas may render objects owned by another BlueprintDocument.  The
address keeps the owning definition, exact instance path, object kind and object
identity explicit so Qt never guesses ownership from geometry or a bare node id.
"""

from dataclasses import dataclass
from typing import Literal


HierarchicalObjectKind = Literal["node", "instance"]


@dataclass(frozen=True, slots=True)
class HierarchicalAuthoringAddress:
    definition_document_id: str
    definition_path: str
    instance_path: str
    object_kind: HierarchicalObjectKind
    object_id: str
    hierarchical_id: str

    def __post_init__(self) -> None:
        if not str(self.definition_path or "").strip():
            raise ValueError("definition_path is required for hierarchical authoring")
        if not str(self.instance_path or "").strip():
            raise ValueError("instance_path is required for hierarchical authoring")
        if self.object_kind not in {"node", "instance"}:
            raise ValueError(f"unsupported hierarchical object kind: {self.object_kind!r}")
        if not str(self.object_id or "").strip():
            raise ValueError("object_id is required for hierarchical authoring")
        if not str(self.hierarchical_id or "").strip():
            raise ValueError("hierarchical_id is required for hierarchical authoring")

    @property
    def editable_in_revision_b(self) -> bool:
        """Revision B opens ordinary child-node layout editing only."""

        return self.object_kind == "node"

    def to_dict(self) -> dict[str, str]:
        return {
            "definition_document_id": str(self.definition_document_id or ""),
            "definition_path": str(self.definition_path or ""),
            "instance_path": str(self.instance_path or ""),
            "object_kind": str(self.object_kind),
            "object_id": str(self.object_id or ""),
            "hierarchical_id": str(self.hierarchical_id or ""),
        }


__all__ = ["HierarchicalAuthoringAddress", "HierarchicalObjectKind"]
