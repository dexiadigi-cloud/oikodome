# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prompt Spark tools: quote on your endpoint first, then approve."""

import logging
import textwrap
import time

import bpy
from bpy.props import EnumProperty, StringProperty

from ..core.api.errors import OikodomeError
from ..core.api.llm_client import LLMUnreachable
from ..core.ui.costs import format_cu
from . import runtime
from .prompt_jobs import BUSY, LABELS, USER_CANCELED

log = logging.getLogger("oikodome.prompt_tools")

TOOLTIP_GENERATE = "Ask your endpoint for a new prompt, then approve it"
TOOLTIP_REWRITE = "Ask your endpoint to rewrite this prompt, then approve it"
TOOLTIP_TRANSLATE = "Ask your endpoint to translate this prompt to English"
TOOLTIP_CAMERA = "Ask your endpoint for the camera language of this shot sequence, then approve it"
MODE_ITEMS = [
    ("GENERATE", "Generate a new prompt", TOOLTIP_GENERATE),
    ("REWRITE", "Rewrite your prompt", TOOLTIP_REWRITE),
    ("CAMERA", "Write the camera language", TOOLTIP_CAMERA),
]


def _poll(context):
    from .operators import _network_poll

    return _network_poll(None, context)


def on_prompt_event(payload):
    """Ignore retired unbound events; only JobSession may deliver prompt results."""


def _report_failure(operator, action, error):
    """Log the real failure; claim a reachability problem only when the client proved one."""
    log.exception("%s failed", action)
    if isinstance(error, LLMUnreachable):
        operator.report(
            {"WARNING"}, "Could not reach your endpoint; check the field and connection"
        )
    elif isinstance(error, OikodomeError):
        operator.report({"WARNING"}, error.reason)
    else:
        operator.report({"WARNING"}, f"{action} failed ({type(error).__name__}: {error})")


def _quote(operator, context, action):
    try:
        runtime.ensure_prompt_jobs().quote(context.scene, operator.lane, action)
    except Exception as error:
        _report_failure(operator, "Prompt request", error)
        return {"CANCELLED"}
    return {"FINISHED"}


class OIKODOME_OT_prompt_spark(bpy.types.Operator):
    bl_idname = "oikodome.prompt_spark"
    bl_label = "Prompt Spark"
    bl_description = TOOLTIP_GENERATE
    lane: StringProperty(default="image")
    mode: EnumProperty(items=MODE_ITEMS, default="GENERATE")

    @classmethod
    def poll(cls, context):
        return _poll(context)

    @classmethod
    def description(cls, context, properties):
        if properties.mode == "REWRITE":
            return TOOLTIP_REWRITE
        if properties.mode == "CAMERA":
            return TOOLTIP_CAMERA
        return TOOLTIP_GENERATE

    def execute(self, context):
        return _quote(self, context, self.mode)


class OIKODOME_OT_prompt_translate(bpy.types.Operator):
    bl_idname = "oikodome.prompt_translate"
    bl_label = "Translate to English"
    bl_description = TOOLTIP_TRANSLATE
    lane: StringProperty(default="image")

    @classmethod
    def poll(cls, context):
        return _poll(context)

    def execute(self, context):
        return _quote(self, context, "TRANSLATE")


class OIKODOME_OT_prompt_approve(bpy.types.Operator):
    bl_idname = "oikodome.prompt_approve"
    bl_label = "Run prompt generation"
    bl_description = "Run this quote once and update the unchanged original prompt"
    quote_id: StringProperty(options={"SKIP_SAVE"})
    approved_cost: StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _poll(context)

    def execute(self, context):
        try:
            runtime.ensure_prompt_jobs().approve(
                self.quote_id, context.scene, approved_cost=self.approved_cost
            )
        except Exception as error:
            _report_failure(self, "Prompt approval", error)
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_prompt_clear(bpy.types.Operator):
    bl_idname = "oikodome.prompt_clear"
    bl_label = "Clear prompt"
    bl_description = "Delete the prompt text"
    bl_options = {"REGISTER", "UNDO"}
    lane: StringProperty(default="image")

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        lane = context.scene.oikodome.lane_state(self.lane)
        if lane is None:
            return {"CANCELLED"}
        lane.prompt = ""
        return {"FINISHED"}


def _elapsed(item):
    """Seconds since the current leg started, or "" when unknown."""
    if not item.started:
        return ""
    return f" ({int(time.monotonic() - item.started)}s)"


class OIKODOME_OT_prompt_cancel(bpy.types.Operator):
    bl_idname = "oikodome.prompt_cancel"
    bl_label = "Cancel prompt job"
    bl_description = "Stop waiting for the running prompt job"
    lane: StringProperty(default="image")

    @classmethod
    def poll(cls, context):
        jobs = runtime.state.prompt_jobs
        if jobs is None:
            return False
        return any(
            item.scene == context.scene and item.phase in BUSY for item in jobs.actions.values()
        )

    def execute(self, context):
        try:
            runtime.ensure_prompt_jobs().cancel(context.scene, self.lane)
        except Exception as error:
            _report_failure(self, "Prompt cancel", error)
            return {"CANCELLED"}
        return {"FINISHED"}


def draw_prompt_status(layout, lane_state, lane):
    jobs = runtime.state.prompt_jobs
    item = jobs.current(bpy.context.scene, lane) if jobs is not None else None
    if item is None:
        return
    if item.phase == "READY":
        # Never promise free: the internal quote is 0 even for a public
        # endpoint, which bills externally. When the config cannot be
        # read, the external text is the safe default.
        try:
            from ..core.api import provider_config

            billed_externally = not provider_config.endpoint_is_local(
                runtime.local_config().base_url
            )
        except Exception:
            billed_externally = True
        if billed_externally:
            layout.label(text="Endpoint bills externally")
        elif item.cost in {"0", "0.0", "0.00"}:
            layout.label(text="Runs free on your endpoint")
        else:
            layout.label(text=f"Cost: {format_cu(item.cost)}")
        row = layout.row()
        row.enabled = (
            lane_state.prompt == item.original_text and lane_state.model_id == item.model_id
        )
        op = row.operator(
            OIKODOME_OT_prompt_approve.bl_idname,
            text=f"Run {LABELS[item.action]}",
            icon="CHECKMARK",
        )
        # Formatting is presentation only; approval stays bound to the exact quote.
        op.quote_id, op.approved_cost = item.identifier, item.cost
    elif item.phase == "QUOTING":
        layout.label(text="Asking your endpoint..." + _elapsed(item), icon="TIME")
        layout.operator("oikodome.prompt_cancel", text="Cancel", icon="X").lane = lane
    elif item.phase in {"SUBMITTING", "POLLING", "READING"}:
        labels = {
            "SUBMITTING": "Sending request...",
            "POLLING": "Model writing prompt...",
            "READING": "Reading prompt...",
        }
        layout.label(text=labels[item.phase] + _elapsed(item), icon="TIME")
        layout.operator("oikodome.prompt_cancel", text="Cancel", icon="X").lane = lane
    elif item.phase == "ERROR":
        if item.error == USER_CANCELED:
            for index, line in enumerate(textwrap.wrap(item.error, 32)):
                layout.label(text=line, icon="INFO" if index == 0 else "NONE")
            return
        for index, line in enumerate(textwrap.wrap(item.error, 32)):
            layout.label(text=line, icon="ERROR" if index == 0 else "NONE")
        if item.request_id:
            layout.operator(
                "oikodome.inspect_saved_jobs", text="Inspect saved jobs", icon="VIEWZOOM"
            )


def _icon_kwargs(name):
    try:
        from . import icons

        return icons.kwargs(name)
    except ImportError:
        return {
            "icon": {
                "dice": "LIGHT_SUN",
                "sparkles": "FILE_REFRESH",
                "translate": "WORLD_DATA",
                "camera": "CAMERA_DATA",
            }.get(name, "QUESTION")
        }


def draw_prompt_row(
    layout, lane_state, lane, text="", placeholder=None, wrap_width=44, max_lines=3
):
    """The prompt as a box of its own, like Oikodome's: a header, the full-width field, the long prompt wrapped
    underneath so it stays readable, and the four prompt tools (dice, sparkles, camera, translate) as a row of equal
    buttons. Rewrite and Translate need a prompt to work on."""
    box = layout.box()
    header = box.row(align=True)
    header.label(text=text or "Prompt", icon="TEXT")
    rows = int(getattr(lane_state, "prompt_rows", 1) or 1)
    grip = header.row(align=True)
    grip.alignment = "RIGHT"
    clear = grip.row(align=True)
    clear.enabled = bool(lane_state.prompt)  # greyed out when there is nothing to delete
    clear.operator(OIKODOME_OT_prompt_clear.bl_idname, text="", icon="TRASH").lane = lane
    grip.prop(
        lane_state, "prompt_rows", text="", icon="FIXED_SIZE"
    )  # drag to grow the box (height)
    field = box.column(align=True)
    field.scale_y = max(
        1.0, float(rows)
    )  # the prompt lives here; drag the height to make it taller
    if placeholder:
        field.prop(lane_state, "prompt", text="", placeholder=placeholder)
    else:
        field.prop(lane_state, "prompt", text="")
    # four equal buttons spanning the box; Blender renders icon-only buttons at a fixed size and never stretches
    # them, so each carries a short label, which makes the row fill the width evenly (like the web app's three tools)
    tools = box.row(align=True)
    op = tools.operator(OIKODOME_OT_prompt_spark.bl_idname, text="New", **_icon_kwargs("dice"))
    op.lane, op.mode = lane, "GENERATE"
    op = tools.operator(
        OIKODOME_OT_prompt_spark.bl_idname, text="Rewrite", **_icon_kwargs("sparkles")
    )
    op.lane, op.mode = lane, "REWRITE"
    op = tools.operator(OIKODOME_OT_prompt_spark.bl_idname, text="Camera", **_icon_kwargs("camera"))
    op.lane, op.mode = lane, "CAMERA"
    tools.operator(
        OIKODOME_OT_prompt_translate.bl_idname, text="Translate", **_icon_kwargs("translate")
    ).lane = lane
    draw_prompt_status(box, lane_state, lane)
    return box


CLASSES = (
    OIKODOME_OT_prompt_spark,
    OIKODOME_OT_prompt_translate,
    OIKODOME_OT_prompt_approve,
    OIKODOME_OT_prompt_cancel,
    OIKODOME_OT_prompt_clear,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
