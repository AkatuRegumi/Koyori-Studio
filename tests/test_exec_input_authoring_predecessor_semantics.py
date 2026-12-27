from __future__ import annotations

from automation_studio.nodes import default_registry
from automation_studio.nodes.port_compatibility import input_port_accepts_multiple_edges


def test_exec_input_accepts_multiple_control_predecessors_without_value_fanin() -> None:
    registry = default_registry()
    gate = registry.get("orchestrator.bounded_cycle_gate")
    exec_in = next(port for port in gate.inputs if port.name == "exec_in")
    assert exec_in.multiple is False
    assert input_port_accepts_multiple_edges(exec_in) is True


def test_non_multiple_data_input_remains_single_source() -> None:
    registry = default_registry()
    target = registry.get("target.from_scene_state")
    scene_state = next(port for port in target.inputs if port.name == "scene_state")
    assert scene_state.layer == "data"
    assert scene_state.multiple is False
    assert input_port_accepts_multiple_edges(scene_state) is False
