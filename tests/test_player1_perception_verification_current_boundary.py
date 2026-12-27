from __future__ import annotations

"""Version-independent current boundary checks for Player-1 perception verification.

Historical V4.501/V4.502 behavior tests prove immutable release behavior.  Exact
implementation spelling checks live here so future release bumps do not turn mutable
current source into historical feature truth.
"""

import ast
import inspect
from pathlib import Path

from automation_studio.resident_product_process import ResidentProductProcess


def test_player1_current_product_process_reuses_one_source_neutral_postcondition_verifier() -> None:
    source = inspect.getsource(ResidentProductProcess.run)
    assert "self._scene_state_postcondition_verifier = SceneStatePostconditionVerifier(" in source
    assert "source_neutral_verifier=self._scene_state_postcondition_verifier" in source
    assert "postcondition_verifier=self._teaching_product_postcondition_verifier.verify" in source
    assert "postcondition_verifier=self._scene_state_postcondition_verifier.verify" in source


def test_player1_current_postcondition_boundary_has_no_second_runner_capture_or_direct_input_import() -> None:
    root = Path(__file__).resolve().parents[1]
    shared_path = root / "automation_studio" / "scene_state_postcondition_verification.py"
    ap1_path = root / "automation_studio" / "supervised_autonomous_practice.py"
    shared_source = shared_path.read_text(encoding="utf-8")
    ap1_source = ap1_path.read_text(encoding="utf-8")
    shared_tree = ast.parse(shared_source)

    imports: list[str] = []
    for node in ast.walk(shared_tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)

    assert not any("runtime_plan.runner" in name for name in imports)
    assert not any("capture" in name.lower() for name in imports)
    assert not any("input_ownership" in name.lower() for name in imports)
    assert "send_input(" not in shared_source
    assert "GuidedTeaching" not in ap1_source
    assert "ResidentRunSavedBlueprintRequest" in ap1_source
    assert "SceneStatePostconditionVerifier" in ap1_source
    # AP1 now pins the final fresh, admitted causal baseline immediately before
    # issue; the earlier decision sample must not masquerade as that baseline.
    assert "causal_baseline = deepcopy(sample)" in ap1_source
    assert "before_scene_state=causal_baseline" in ap1_source
