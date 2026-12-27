from __future__ import annotations

from types import SimpleNamespace

import pytest

from automation_studio.canonical_product_run_service import (
    _exception_failure_provenance,
)
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.product_failure_presentation import (
    render_product_failure_diagnostics,
)
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopIOError,
    _compiled_output_transport,
)


def _node(
    node_id: str,
    *,
    spec: str,
    op: str,
    transport_id: str,
    backend_id: str,
    source_resource_id: str,
):
    transport = OutputTransportResource(
        transport_id=transport_id,
        backend_id=backend_id,
        source_resource_id=source_resource_id,
    )
    return SimpleNamespace(
        id=node_id,
        spec=spec,
        op=op,
        params={"compiled_output_transport": transport.to_compiled_dict()},
    )


def test_supervised_desktop_error_legacy_combined_message_is_typed_without_string_regression() -> None:
    exc = SupervisedDesktopIOError(
        "SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED:fixture.backend"
    )
    assert exc.code == "SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED"
    assert exc.detail == "fixture.backend"
    assert str(exc) == (
        "SUPERVISED_DESKTOP_IO_BACKEND_NOT_REGISTERED:fixture.backend"
    )


def test_output_transport_ambiguity_preserves_exact_conflicting_nodes_and_resources() -> None:
    nodes = [
        _node(
            "key_right",
            spec="input.key_press",
            op="key_press",
            transport_id="transport.sendinput",
            backend_id="sendinput_scancode",
            source_resource_id="resource.output.sendinput",
        ),
        _node(
            "click_item",
            spec="input.mouse_click",
            op="mouse_click",
            transport_id="transport.pyautogui",
            backend_id="foreground_pyautogui",
            source_resource_id="resource.output.pyautogui",
        ),
    ]

    with pytest.raises(SupervisedDesktopIOError) as captured:
        _compiled_output_transport(SimpleNamespace(), nodes)

    exc = captured.value
    assert exc.code == "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_AMBIGUOUS"
    assert "key_right[input.key_press]" in exc.detail
    assert "transport.sendinput/sendinput_scancode" in exc.detail
    assert "click_item[input.mouse_click]" in exc.detail
    assert "transport.pyautogui/foreground_pyautogui" in exc.detail
    assert exc.diagnostics["unique_transport_count"] == 2
    assert exc.diagnostics["consumer_binding_count"] == 2
    assert exc.diagnostics["omitted_binding_count"] == 0
    assert [item["node_id"] for item in exc.diagnostics["bindings"]] == [
        "key_right",
        "click_item",
    ]


def test_same_output_transport_reused_by_multiple_consumers_is_not_ambiguous() -> None:
    nodes = [
        _node(
            "key_left",
            spec="input.key_press",
            op="key_press",
            transport_id="transport.shared",
            backend_id="sendinput_scancode",
            source_resource_id="resource.output.shared",
        ),
        _node(
            "key_right",
            spec="input.key_press",
            op="key_press",
            transport_id="transport.shared",
            backend_id="sendinput_scancode",
            source_resource_id="resource.output.shared",
        ),
    ]
    transport = _compiled_output_transport(SimpleNamespace(), nodes)
    assert transport is not None
    assert transport.transport_id == "transport.shared"
    assert transport.backend_id == "sendinput_scancode"


def test_canonical_failure_provenance_and_cend_projection_keep_structured_context() -> None:
    exc = SupervisedDesktopIOError(
        "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_AMBIGUOUS",
        "fixture conflict",
        diagnostics={
            "kind": "output_transport_ambiguity",
            "unique_transport_count": 2,
            "bindings": [
                {
                    "node_id": "key_right",
                    "transport_id": "transport.sendinput",
                    "backend_id": "sendinput_scancode",
                },
                {
                    "node_id": "click_item",
                    "transport_id": "transport.pyautogui",
                    "backend_id": "foreground_pyautogui",
                },
            ],
        },
    )
    provenance = _exception_failure_provenance(exc, phase="materialization")

    assert provenance["typed_error_code"] is True
    assert provenance["error_code"] == (
        "SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_AMBIGUOUS"
    )
    assert provenance["error_detail"] == "fixture conflict"
    assert provenance["diagnostic_context"]["unique_transport_count"] == 2

    receipt = SimpleNamespace(
        terminal_reason="canonical_product_run_materialization_failed",
        phase="materialization",
        error=f"SupervisedDesktopIOError: {exc}",
        failure_provenance=provenance,
    )
    rendered = render_product_failure_diagnostics(receipt)
    assert "阶段：materialization" in rendered
    assert "错误代码：SUPERVISED_DESKTOP_IO_OUTPUT_TRANSPORT_AMBIGUOUS" in rendered
    assert "原因：fixture conflict" in rendered
    assert "诊断上下文：" in rendered
    assert '"node_id": "key_right"' in rendered
    assert '"backend_id": "foreground_pyautogui"' in rendered
    assert "原始错误：" in rendered


def test_cend_projection_falls_back_to_raw_error_when_typed_provenance_is_absent() -> None:
    receipt = SimpleNamespace(
        terminal_reason="canonical_product_run_materialization_failed",
        phase="materialization",
        error="legacy materialization failure",
        failure_provenance={},
    )
    rendered = render_product_failure_diagnostics(receipt)
    assert "阶段：materialization" in rendered
    assert "原始错误：legacy materialization failure" in rendered
