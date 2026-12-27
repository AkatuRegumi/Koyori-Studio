"""Expose Koyori evidence and blueprint proposals through the optional local stdio SDK."""
from __future__ import annotations

import argparse
from functools import wraps
from inspect import signature
import json
from pathlib import Path
import sys


def main(argv=None):
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=root)
    parser.add_argument("--allow-root", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    try:
        from mcp.server import MCPServer
        import mcp.types as mcp_types
        from pydantic import StrictInt
    except ImportError:
        print("Koyori MCP Server requires mcp==2.0.0 in the selected Python environment.", file=sys.stderr)
        return 2

    sys.path.insert(0, str(root))
    from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway, KoyoriMcpGatewayError

    gateway = KoyoriMcpGateway(args.project_root, allowed_roots=args.allow_root)
    server = MCPServer("Koyori")

    def expose(method, *, with_image: bool = False, strict_integers=()):
        @wraps(method)
        def tool(*tool_args, **kwargs):
            try:
                result = method(*tool_args, **kwargs)
            except KoyoriMcpGatewayError as exc:
                result = {"ok": False, "real_input": False, "error_code": exc.code, **exc.details}
            except (OSError, RuntimeError, ValueError):
                # Owner exceptions can include file contents and paths. Keep
                # those diagnostics local to the product rather than MCP.
                result = {"ok": False, "real_input": False, "error_code": "MCP_TOOL_FAILED"}
            if not with_image:
                return result
            structured = dict(result)
            image = structured.pop("_mcp_image", None)
            content = [mcp_types.TextContent(type="text", text=json.dumps(structured, ensure_ascii=False))]
            if isinstance(image, dict) and image.get("data_base64") and image.get("mime_type"):
                content.append(mcp_types.ImageContent(
                    type="image", data=image["data_base64"], mimeType=image["mime_type"],
                ))
            return mcp_types.CallToolResult(content=content, structuredContent=structured)

        if strict_integers:
            # Keep MCP's argument parser from coercing booleans or strings
            # before the authoring owner sees the integer parameters.
            original = signature(method, eval_str=True)
            tool.__signature__ = original.replace(parameters=[
                param.replace(annotation=StrictInt) if param.name in strict_integers else param
                for param in original.parameters.values()
            ])
        server.tool(structured_output=None if with_image else True)(tool)

    for method in (
        gateway.koyori_status, gateway.koyori_list_blueprints, gateway.koyori_validate_blueprint,
        gateway.koyori_read_blueprint, gateway.koyori_propose_blueprint_patch, gateway.koyori_get_patch_status,
        gateway.koyori_read_stage_context, gateway.koyori_propose_outline_stage_fill,
        gateway.koyori_authoring_guide,
        gateway.koyori_draft_capability_plan,
        gateway.koyori_query_authoring_catalog, gateway.koyori_propose_new_blueprint,
        gateway.koyori_export_computer_use_blueprint, gateway.koyori_crop_observation_template,
        gateway.koyori_run_saved_blueprint, gateway.koyori_get_run_status, gateway.koyori_stop_run,
        gateway.koyori_query_evidence_summary, gateway.koyori_diagnose_run_repair,
        gateway.koyori_run_l2_replay, gateway.koyori_inspect_recent_runs, gateway.koyori_query_learned_capabilities,
        gateway.koyori_plan_autonomous_goal, gateway.koyori_evaluate_belief_scouting,
        gateway.koyori_propose_observation_environment, gateway.koyori_query_practice_permissions,
        gateway.koyori_get_practice_status, gateway.koyori_get_task_agenda_status,
        gateway.koyori_stop_practice_session,
        gateway.koyori_computer_use_status, gateway.koyori_computer_use_start,
        gateway.koyori_computer_use_stop,
    ):
        expose(method)
    expose(gateway.koyori_start_supervised_goal,
           strict_integers=("expected_permission_revision", "verification_window_ms"))
    expose(gateway.koyori_propose_composed_blueprint,
           strict_integers=("repeat_count", "round_wait_ms", "max_recovery_attempts"))
    expose(gateway.koyori_computer_use_observe, with_image=True)
    expose(gateway.koyori_computer_use_act, with_image=True)
    try:
        server.run()
    finally:
        gateway.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
