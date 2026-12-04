# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The sidebar tab: three panels. The main panel (Blockout on your own
endpoint), "Jobs" (what is running) and "Agents" (the MCP server)."""

import textwrap
import time

import bpy

from ..core.api.errors import OikodomeError
from . import job_recovery, result_previews, runtime

KIND_ICON = {
    "image": "IMAGE_DATA",
    "video": "FILE_MOVIE",
    "3d": "MESH_DATA",
    "material": "MATERIAL",
    "audio": "SPEAKER",
    "workflow": "NODETREE",
}

STATUS_TEXT = {
    "preparing": "Prompt Spark is writing the look",
    "submitting": "submitting",
    "queued": "queued",
    "in-progress": "working",
}


def draw_message(layout):
    message = runtime.message_visible()
    if message:
        layout.label(text=message[:80])


def draw_endpoint_strip(layout, context):
    """Which endpoint the local features will use; a link to fix it."""
    try:
        config = runtime.local_config()
    except OikodomeError as error:
        layout.label(text="Endpoint needs attention", icon="ERROR")
        layout.label(text=error.reason[:80])
        return
    box = layout.box()
    box.label(text=f"Endpoint: {config.base_url}", icon="HOME")
    box.label(text=f"Model: {config.model}", icon="INFO")
    if runtime.state.local_check_status == "error":
        box.label(text=runtime.state.local_check_label[:80], icon="ERROR")


class OIKODOME_PT_main(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Oikodome"
    bl_label = "Oikodome"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        draw_endpoint_strip(layout, context)
        draw_blockout_tab(layout, context)
        from . import image_tools

        image_tools.draw_image_tab(layout, context)
        # Prompt Spark's home: a scratch prompt field (the image lane's
        # text state) with New / Rewrite / Translate on your endpoint.
        from . import prompt_tools

        lane_state = context.scene.oikodome.lane_state("image")
        if lane_state is not None:
            prompt_tools.draw_prompt_row(
                layout, lane_state, "image", text="Prompt Spark", placeholder="describe an image..."
            )
        draw_message(layout)


def draw_mcp_lane(layout, context):
    from . import mcp_service

    st = mcp_service.status()
    box = layout.box()
    box.label(text="Let agents build in this Blender", icon="PLUGIN")
    if st["running"]:
        box.label(text=f"Running on {st['url']}", icon="CHECKMARK")
        box.label(text=f"{st['calls']} tool calls served")
        box.operator("oikodome.mcp_stop", icon="PAUSE")
    else:
        box.label(text=st["error"] or "Stopped", icon="ERROR" if st["error"] else "INFO")
        box.operator("oikodome.mcp_start", icon="PLAY")
    prefs = runtime.prefs()
    if prefs is not None:
        box.prop(prefs, "mcp_allow_python")
    box = layout.box()
    box.label(text="Connect a client (writes its config)", icon="LINKED")
    found = [client for client in mcp_service.connect_clients() if client.detected]
    col = box.column(align=True)
    for client in found:
        col.operator("oikodome.mcp_connect", text=client.label, icon="LINKED").client = client.key
    if not found:
        box.label(text="No supported client found; copy a setup below", icon="INFO")
    for line in mcp_service.connect_report:
        box.label(text=line)
    box = layout.box()
    box.label(text="Or copy the setup", icon="COPYDOWN")
    col = box.column(align=True)
    for kind, label in (
        ("claude_code", "Claude Code"),
        ("cursor", "Cursor"),
        ("claude_desktop", "Claude Desktop (stdio)"),
        ("codex", "Codex"),
        ("curl", "curl test"),
        ("generic", "Any MCP client"),
    ):
        col.operator("oikodome.mcp_copy", text=label, icon="CONSOLE").kind = kind
    box.label(
        text="Tools: scene, objects, Python, API help, screenshots, camera path, models, cost, generate, import",
        icon="INFO",
    )


# -- results ------------------------------------------------------------------


def _short_prompt(rec, limit=40):
    text = (
        rec.meta.get("prompt") or rec.meta.get("spark_look") or rec.meta.get("look") or ""
    ).strip()
    if not text:
        text = rec.meta.get("model_name") or rec.model_id
    return text if len(text) <= limit else text[: limit - 1] + "…"


def draw_active_job(layout, rec):
    """One unfinished job: its status, any review error and its saved-job controls."""
    box = layout.box()
    row = box.row(align=True)
    row.label(text=_short_prompt(rec, 44), icon=KIND_ICON.get(rec.kind, "TIME"))
    model = rec.meta.get("model_name", rec.model_id)
    status = STATUS_TEXT.get(rec.status, rec.status)
    progress = f" {int(rec.progress * 100)}%" if rec.status == "in-progress" else ""
    box.label(text=f"{model}: {status}{progress}", icon="TIME")
    if rec.error:
        box.operator(
            "oikodome.error_details", text="Job needs review", icon="ERROR"
        ).local_id = rec.local_id
    result_previews.draw(box, rec)
    job_recovery.draw_controls(box, rec)


def failing_job_rows(jobs_view):
    """Finished rows that still carry an error, for the Jobs panel.

    The panel used to draw only running jobs, so a failed row's cause
    was invisible after Inspect. A row shows for an hour after its
    attempt, then clears; rows with no recorded time stay, and the log
    holds the full history.
    """
    now = time.time()
    kept = []
    for row in jobs_view:
        if not row.is_terminal or not row.error:
            continue
        created_at = getattr(row, "created_at", 0.0)
        if created_at and now - created_at >= 3600:
            continue
        kept.append(row)
    return kept[:5]


def draw_failing_job(layout, rec):
    """One finished, failed row: its lane, status, and cause lines."""
    box = layout.box()
    box.label(text=f"{rec.lane}: {rec.status}", icon="ERROR")
    for index, line in enumerate(textwrap.wrap(rec.error, 32)):
        box.label(text=line, icon="NONE" if index else "ERROR")


def draw_blockout_tab(layout, context):
    """Prompt to Blockout: describe a scene, your model designs a greybox, then refine or rebuild it."""
    from ..core.scene import blockout as core
    from . import blockout as bo

    props = context.scene.oikodome_blockout
    box = layout.box()
    box.label(text="Prompt to Blockout", icon="MESH_CUBE")
    box.prop(props, "prompt", text="")
    row = box.row(align=True)
    row.prop(props, "scene_type", text="")
    row.prop(props, "scale", text="")
    box.prop(
        props,
        "orientation",
        text="Orientation",
        placeholder="north wall at +Y, gate faces south...",
    )
    box.operator("oikodome.blockout_design", text="Design scene", icon="MOD_BUILD")

    plan = bo.stored_plan(context.scene)
    if plan:
        summary = core.plan_summary(plan)
        info = layout.box()
        info.label(
            text=f"{summary['total']} elements  ·  {len(summary['by_group'])} group(s)",
            icon="OUTLINER_OB_GROUP_INSTANCE",
        )
        grid = info.grid_flow(columns=2, align=True, even_columns=True)
        for cat, count in sorted(summary["by_category"].items(), key=lambda kv: (-kv[1], kv[0])):
            label = core.CATEGORIES.get(cat, core.CATEGORIES[core.DEFAULT_CATEGORY])[0]
            grid.label(text=f"{label}: {count}", icon="LAYER_ACTIVE")
        actions = info.row(align=True)
        actions.operator("oikodome.blockout_build", text="Build plan", icon="FILE_REFRESH")
        actions.operator("oikodome.blockout_clear", text="Clear", icon="TRASH")
        info.operator(
            "oikodome.blockout_copy_geography",
            text="Copy geography note",
            icon="COPY_ID",
        )
        refine = layout.box()
        refine.label(text="Refine", icon="GREASEPENCIL")
        rrow = refine.row(align=True)
        rrow.prop(
            props, "refine", text="", placeholder="add a second floor, taller tower, more stalls..."
        )
        rrow.operator("oikodome.blockout_refine", text="Refine scene", icon="MOD_BUILD")
    bo.draw_status(layout, context.scene)
    layout.label(
        text="Generate a plan, then build its grouped primitives locally.",
        icon="INFO",
    )


class OIKODOME_PT_jobs(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Oikodome"
    bl_label = ""
    bl_order = 1

    def draw_header(self, context):
        active = sum(1 for r in runtime.state.jobs_view if not r.is_terminal)
        self.layout.label(
            text="Jobs" if not active else ("1 Job" if active == 1 else f"{active} Jobs")
        )

    def draw(self, context):
        layout = self.layout
        layout.operator(
            "oikodome.inspect_saved_jobs", text="Inspect saved jobs", icon="FILE_REFRESH"
        )
        layout.operator("oikodome.open_log", text="Open Oikodome log", icon="TEXT")
        active = [r for r in runtime.state.jobs_view if not r.is_terminal]
        for rec in active:
            draw_active_job(layout, rec)
        for rec in failing_job_rows(runtime.state.jobs_view):
            draw_failing_job(layout, rec)
        if not active and not failing_job_rows(runtime.state.jobs_view):
            layout.label(text="No job running", icon="CHECKMARK")


class OIKODOME_PT_agents(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Oikodome"
    bl_label = "Agents (MCP)"
    bl_order = 3
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        draw_mcp_lane(self.layout, context)


CLASSES = (OIKODOME_PT_main, OIKODOME_PT_jobs, OIKODOME_PT_agents)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
