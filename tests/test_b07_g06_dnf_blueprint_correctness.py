from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2, validate_blueprint_v2
from automation_studio.nodes import EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT, default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "examples" / "b07_dnf_role_abyss_graduation"
MAIN = BASE / "MainRoleAbyssLoop.blueprint_v2.json"
READ = BASE / "ReadAndSelectCharacter.blueprint_v2.json"
DEEP = BASE / "DeepAbyssRun.blueprint_v2.json"
CHILDREN = (
    READ,
    BASE / "WithdrawAbyssTickets.blueprint_v2.json",
    BASE / "EnterAbyssDungeon.blueprint_v2.json",
    DEEP,
    BASE / "ReturnToCharacterSelect.blueprint_v2.json",
)
HOSTS = ("ocr_executor", "probe_executor", "input_executor")


def _plan():
    return compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(MAIN),
        default_registry(),
        source_path=MAIN,
        execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        available_host_capabilities=HOSTS,
    )


def _edge_map(project):
    return {edge.id: edge for edge in project.edges}


def test_g06_all_blueprints_validate_and_compile_through_canonical_hierarchy() -> None:
    registry = default_registry()
    for path in (*CHILDREN, MAIN):
        project = load_blueprint_v2(path)
        report = validate_blueprint_v2(
            project,
            registry,
            source_path=path,
            execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            available_host_capabilities=HOSTS,
        )
        assert report.ok, (path.name, report.errors, [item.to_dict() for item in report.diagnostics])
    plan = _plan()
    assert plan.meta["canonical_hierarchical_unique_runner"] is True
    assert plan.meta["canonical_hierarchical_instance_count"] == 5


def test_g06_role_plan_is_parent_authority_and_ocr_miss_never_advances_it() -> None:
    root = load_blueprint_v2(MAIN)
    read = load_blueprint_v2(READ)
    assert root.node_map()["role_plan"].spec == "data.literal"
    assert root.node_map()["role_plan"].params["value"] == []
    parent_edge = next(
        edge for edge in root.edges
        if edge.kind == "data"
        and edge.src_node == "role_plan"
        and edge.dst_node == "read_character"
        and edge.dst_port == "configured_roles"
    )
    assert parent_edge.src_port == "value"

    assert "configured_roles" not in read.node_map()
    cfg_port = next(
        p for p in read.blueprint_interface.ports
        if p.interface_port_id == "configured_roles"
    )
    assert cfg_port.required and cfg_port.edge_kind == "data"

    edges = _edge_map(read)
    assert edges["e_empty_config_failure"].dst_node == "fail_log"
    assert edges["e_branch_no_role"].dst_node == "no_role_log"
    assert edges["e_notfound_visible_find"].dst_node == "visible_role_find"
    assert edges["e_visible_missing_fatigue_skip"].dst_node == "skip_role_index"
    assert edges["e_visible_missing_role_fail"].dst_node == "fail_log"
    assert edges["e_zero_fatigue_skip"].dst_node == "skip_role_index"
    assert edges["e_click_role_switch"].dst_node == "role_switch_click"
    assert edges["e_role_switch_waitmain"].dst_node == "wait_game_main"
    assert edges["d_all_records_find"].src_node == "transform"
    assert edges["d_all_records_find"].src_port == "records"
    assert edges["d_role_names_visible_find"].src_node == "role_not_header"

    plan = _plan()
    cfg = plan.node_map()["read_character/config_passthrough"]
    assert cfg.input_bindings["value"].source_node == "role_plan"
    find_role = plan.node_map()["read_character/find_role"]
    assert find_role.input_bindings["collection"].source_node == "read_character/transform"
    assert find_role.params["operator"] == "contains"
    visible_find = plan.node_map()["read_character/visible_role_find"]
    assert visible_find.input_bindings["collection"].source_node == "read_character/role_not_header"
    role_switch = plan.node_map()["read_character/role_switch_click"]
    assert role_switch.spec == "input.mouse_click"
    assert role_switch.params["target_mode"] == "current_pointer"
    assert role_switch.params["hold_ms"] == 50
    assert "read_character/eligible" not in plan.node_map()


def test_g06_window_client_coordinates_and_exact_current_foreground_transport_are_explicit() -> None:
    root = load_blueprint_v2(MAIN)
    assert root.node_map()["binding_role_ocr_region"].params["space"] == "window_client"
    plan = _plan()
    transports = [
        item for item in plan.resources
        if item.resource_type == "output_transport"
        and item.value.get("transport_id") == "output_transport:b07_dnf_foreground"
    ]
    assert transports
    assert {item.value["backend_id"] for item in transports} == {
        "current_foreground_pyautogui"
    }
    policies = [
        item for item in plan.resources
        if item.resource_type == "supervised_desktop_io_policy"
        and item.value.get("policy_id") == "supervised_policy:b07_dnf_role_abyss"
    ]
    assert policies
    assert all(
        set(item.value["allowed_coordinate_spaces"]) == {"screen", "window_client"}
        for item in policies
    )


def test_g06_deep_run_is_bounded_reactive_and_num1_is_real_numpad_key() -> None:
    deep = load_blueprint_v2(DEEP)
    nodes = deep.node_map()
    assert nodes["cycle_gate"].spec == "orchestrator.bounded_cycle_gate"
    assert nodes["cycle_gate"].params["max_cycles"] == 10000
    assert nodes["cycle_gate"].params["max_elapsed_ms"] == 900000
    assert nodes["cycle_gate"].params["max_dispatches"] == 65536
    assert nodes["gather_items"].params["key"] == "num1"
    assert nodes["probe_merchant_primary"].spec == "vision.template_match"
    assert nodes["probe_merchant_secondary"].spec == "vision.template_match"
    assert nodes["wait_again_available"].params["timeout"] == 0.12
    assert [n.id for n in deep.nodes if n.spec == "core.wait"] == ["tap_gap"]

    edges = _edge_map(deep)
    assert edges["e_exhausted_clean_to_special"].dst_node == "probe_special_item"
    assert edges["e_special_clean_to_merchant_a"].dst_node == "probe_merchant_primary"
    assert edges["e_merchant_a_clean_to_b"].dst_node == "probe_merchant_secondary"
    assert edges["e_merchant_b_clean_to_again"].dst_node == "wait_again_available"
    assert edges["e_again_clean_loop"].dst_node == "cycle_gate"
    assert edges["e_exhausted_error_cleanup"].dst_node == "cleanup_release"
    assert edges["e_special_error_cleanup"].dst_node == "cleanup_release"
    assert edges["e_merchant_a_error_cleanup"].dst_node == "cleanup_release"
    assert edges["e_merchant_b_error_cleanup"].dst_node == "cleanup_release"
    assert edges["e_again_error_cleanup"].dst_node == "cleanup_release"


def test_g06_clean_miss_and_probe_error_are_separated_using_recognition_ok() -> None:
    deep = load_blueprint_v2(DEEP)
    nodes = deep.node_map()
    for getter in (
        "exhausted_ok",
        "special_ok",
        "merchant_primary_ok",
        "merchant_secondary_ok",
        "again_available_ok",
    ):
        assert nodes[getter].spec == "data.object_get"
        assert nodes[getter].params["path"] == "ok"
    for probe, getter in (
        ("probe_again_exhausted", "exhausted_ok"),
        ("probe_special_item", "special_ok"),
        ("probe_merchant_primary", "merchant_primary_ok"),
        ("probe_merchant_secondary", "merchant_secondary_ok"),
        ("wait_again_available", "again_available_ok"),
    ):
        assert any(
            e.kind == "data"
            and e.src_node == probe
            and e.src_port == "result"
            and e.dst_node == getter
            and e.dst_port == "value"
            for e in deep.edges
        )


def test_g06_root_binding_surface_keeps_user_assets_explicit() -> None:
    root = load_blueprint_v2(MAIN)
    assert root.meta["pending_unique_visual_asset_count"] == 23
    assert root.meta["pending_binding_edge_count"] == 25
    assert root.node_map()["binding_abyss_target_area_marker"].params["path"].endswith(
        "PENDING_special_item_marker.png"
    )
    assert root.node_map()["binding_battle_drop_ready"].params["path"].endswith(
        "PENDING_merchant_primary.png"
    )
    assert root.node_map()["binding_merchant_secondary"].params["path"].endswith(
        "PENDING_merchant_secondary.png"
    )
    assert root.node_map()["binding_pickup_complete_marker"].params["path"].endswith(
        "PENDING_merchant_confirm.png"
    )
    assert root.meta["binding_semantic_migrations"]["binding_battle_drop_ready"] == (
        "merchant_primary"
    )


def test_g06_ticket_amount_has_one_blueprint_authority_not_a_dead_parent_variable() -> None:
    root = load_blueprint_v2(MAIN)
    withdraw = load_blueprint_v2(BASE / "WithdrawAbyssTickets.blueprint_v2.json")
    assert "set_ticket_amount" not in root.node_map()
    assert withdraw.node_map()["type_amount"].params["text"] == "1234"
    assert root.meta["abyss_ticket_amount_param"] == (
        "WithdrawAbyssTickets.type_amount.text=1234"
    )
