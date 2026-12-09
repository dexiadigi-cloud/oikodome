# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The local MCP job tools, rebuilt from source like the server sends them.

The handlers need Blender, so this suite pins the contract an agent sees:
the ten tool names in registration order, their required arguments, the
estimate/approve pairing, and the approval wording (show the request and
the exact cost, approve only on the user's explicit approval, never
repeat an uncertain submission). End-to-end handler proof lives in the
Blender smoke, not here.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("mcp_tool_sizes", ROOT / "tools/mcp_tool_sizes.py")
sizer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sizer)

LOCAL_TOOLS = [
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
]


def local_entries():
    entries = {entry["name"]: entry for entry in sizer.payload()}
    return [entries[name] for name in LOCAL_TOOLS]


def test_local_tools_register_after_the_scene_tools():
    names = [entry["name"] for entry in sizer.payload()]
    assert names[-len(LOCAL_TOOLS) :] == LOCAL_TOOLS


def test_estimate_and_approve_pairs_bind_the_exact_cost():
    entries = {entry["name"]: entry for entry in local_entries()}
    for estimate, approve in (
        ("estimate_blockout", "approve_blockout"),
        ("estimate_prompt", "approve_prompt"),
    ):
        assert entries[estimate]["inputSchema"]["required"] == ["action"]
        assert entries[approve]["inputSchema"]["required"] == ["quote_id", "approved_cost"]
        text = entries[approve]["description"]
        assert "explicitly approves" in text
        assert "exact cost" in text
        assert "Never repeat an uncertain submission" in text


def test_local_tool_required_arguments():
    entries = {entry["name"]: entry for entry in local_entries()}
    assert entries["list_local_jobs"]["inputSchema"]["required"] == []
    assert entries["job_status"]["inputSchema"]["required"] == ["request_id"]
    assert entries["prepare_blockout_plan"]["inputSchema"]["required"] == [
        "context_id",
        "request_id",
        "expected_revision",
    ]
    assert entries["blockout_plan_status"]["inputSchema"]["required"] == ["context_id", "review_id"]
    assert entries["apply_blockout_plan"]["inputSchema"]["required"] == ["context_id", "review_id"]
    assert entries["discard_quote"]["inputSchema"]["required"] == ["quote_id"]


def test_no_local_tool_description_names_a_hosted_service():
    for entry in local_entries():
        text = entry["description"]
        assert "Creative Units" not in text
        assert "Oikodome" not in text
        assert "configured endpoint" in text or "Local only" in text
