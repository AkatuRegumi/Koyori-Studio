from __future__ import annotations

import ast
import inspect
from pathlib import Path

from automation_studio.verified_gameplay_skill_binding import (
    VerifiedGameplaySkillBindingService,
)


def test_player1_current_verified_skill_requires_fresh_pre_action_scene_before_submission() -> None:
    source = inspect.getsource(VerifiedGameplaySkillBindingService.verify)

    observe = source.index("pre_action_scene = self._observe_pre_action_scene()")
    gate = source.index('"stage": "precondition_verification"')
    submit = source.index("self._inbox.submit(")

    assert observe < gate < submit
    assert "read_scene_path(" in source
    assert "scene_state_predicate_satisfied(" in source
    assert '"canonical_submission_performed": False' in source
    assert "transition_baseline_scene = deepcopy(pre_action_scene)" in source


def test_player1_current_verified_skill_boundary_owns_no_capture_input_or_runner() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "automation_studio" / "verified_gameplay_skill_binding.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))

    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)

    assert not any("runtime_plan.runner" in name for name in imports)
    assert not any("services.input_service" in name for name in imports)
    assert not any("capture_backend" in name for name in imports)
    assert not any("wgc_" in name.lower() or "mss_" in name.lower() for name in imports)


def test_player1_workbench_explains_pre_action_gate_to_human_operator() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert "请亲自选定输入方式" in source
    assert "动作前必须满足所选条件，否则不发送真实输入" in source
    assert "验证时会重新读取动作前状态" in source
    assert 'remembered_pre_path = _text(remembered.get("pre_scene_path"))' in source
    assert 'if semantic_rows else "navigation.target_id"' in source
    assert '_text(remembered.get("pre_operator")) or "truthy"' in source
    assert '_text(remembered.get("pre_expected_text")) or "null"' in source
