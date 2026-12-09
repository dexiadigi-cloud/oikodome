# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Installed tool contracts and authenticated discovery of their descriptions.

Only the current registry is covered here: the scene tools in
`mcp.tools_blender` and the local job tools in `mcp.tools_local`. The
retired Scenario tools (model catalog, hosted generation, workflow and
asset-library tools, `wait_for_job`, `import_result`, `recover_local_job`
and the rest) are asserted absent below, not exercised: their module is
gone, and no contract fixture may import it.
"""

import json
import socket
import unittest
import urllib.request

from helpers import submodule

CURRENT_TOOLS = (
    "scene_summary",
    "object_detail",
    "execute_python",
    "select_objects",
    "set_frame",
    "screenshot_viewport",
    "camera_path",
    "render_still",
    "capture_views",
    "blender_api_help",
    "datablocks_summary",
    "estimate_blockout",
    "approve_blockout",
    "estimate_prompt",
    "approve_prompt",
    "discard_quote",
    "list_local_jobs",
    "job_status",
    "prepare_blockout_plan",
    "blockout_plan_status",
    "apply_blockout_plan",
)

# Tools the retired Scenario module used to serve. None of them is in the
# current registry; if one returns, its contract test returns with it.
RETIRED_TOOLS = (
    "list_models",
    "model_schema",
    "model_defaults",
    "estimate_cost",
    "generate",
    "wait_for_job",
    "import_result",
    "recover_local_job",
    "recover_cloud_job",
    "cancel_prepared_job",
    "list_generations",
    "upload_reference",
    "capture_reference",
    "reference_upload_status",
    "list_reference_uploads",
    "recover_reference_upload",
    "read_prompt_result",
    "read_model_text",
    "inspect_result_previews",
    "prepare_result_application",
    "apply_result_application",
    "list_assets",
    "search_assets",
    "list_collections",
    "prepare_asset_organization",
    "apply_asset_organization",
    "asset_organization_status",
    "list_workflows",
    "workflow_schema",
    "estimate_workflow",
    "run_workflow",
    "discard_workflow_estimate",
    "workflow_job_steps",
    "decide_workflow_step",
    "prepare_film_composition",
    "film_composition_review",
    "estimate_film_composition",
    "generate_film_composition",
    "prepare_film_review",
    "film_review_status",
    "build_film_review",
    "film_export_sources",
    "prepare_film_export",
    "render_film_export",
    "film_export_review",
    "film_case_study_sources",
    "prepare_film_case_study",
    "export_film_case_study",
    "film_case_study_review",
    "film_capture_sources",
    "prepare_film_capture",
    "render_film_capture",
    "film_capture_review",
    "upload_film_capture",
    "film_shot_sources",
    "film_timeline_sources",
    "prepare_film_timeline",
    "film_timeline_review",
    "build_film_timeline",
    "prepare_film_shot",
    "film_shot_review",
    "build_film_shot",
    "estimate_film_task",
    "approve_film_task",
    "film_recipe",
    "bind_film_upload",
    "discard_film_estimate",
)


class McpContractTests(unittest.TestCase):
    def test_http_discovery_exposes_all_real_tool_contracts(self):
        protocol = submodule("mcp.protocol")
        server_module = submodule("mcp.server")
        registry = protocol.Registry()
        for spec in (*submodule("mcp.tools_blender").SPECS, *submodule("mcp.tools_local").SPECS):
            registry.add(spec)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        server = server_module.McpServer(
            "127.0.0.1",
            port,
            registry,
            {"name": "test", "version": "0"},
        )
        try:
            host, port = server.start()
            request = urllib.request.Request(
                f"http://{host}:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                tools = json.load(response)["result"]["tools"]
            self.assertEqual(len(tools), len(CURRENT_TOOLS))
            for name in CURRENT_TOOLS:
                self.assertIn(name, {tool["name"] for tool in tools})
            for tool in tools:
                self.assertIn("Args:", tool["description"])
                self.assertIn("Returns:", tool["description"])
            status = next(tool for tool in tools if tool["name"] == "job_status")
            self.assertEqual(set(status["inputSchema"]["properties"]), {"request_id"})
            self.assertEqual(status["inputSchema"]["required"], ["request_id"])
        finally:
            server.stop()

    def test_retired_scenario_tools_are_absent_from_the_registry(self):
        names = {
            spec.name
            for spec in (
                *submodule("mcp.tools_blender").SPECS,
                *submodule("mcp.tools_local").SPECS,
            )
        }
        self.assertEqual(names, set(CURRENT_TOOLS))
        for name in RETIRED_TOOLS:
            self.assertNotIn(name, names)

    def test_installed_registry_matches_generated_reference(self):
        from gen_mcp_docs import GROUPS, ROOT, parse_specs

        expected = {tool["name"] for _, path in GROUPS for tool in parse_specs(ROOT / path)}
        service = submodule("blender.mcp_service")
        self.assertEqual(set(service.build_registry().names()), expected)
