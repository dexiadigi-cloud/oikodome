# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Operators: endpoint test, job error details, MCP controls, small utilities."""

import textwrap

import bpy
from bpy.props import StringProperty

from ..core.api.errors import OikodomeError
from . import desktop, mcp_service, runtime


def _network_poll(cls, context):
    """Shared operator poll: the configured endpoint must be usable now."""
    return runtime.provider_online()


def _local_check_poll():
    """Timer: keep the Preferences view fresh while a local check runs."""
    if runtime.state.local_check_status == "pending":
        return 0.25
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()
    return None


class OIKODOME_OT_test_local_connection(bpy.types.Operator):
    bl_idname = "oikodome.test_local_connection"
    bl_label = "Test local connection"
    bl_description = "Ask the local endpoint which models it offers"

    def execute(self, context):
        try:
            runtime.request_local_connection_check()
        except OikodomeError as err:
            self.report({"ERROR"}, f"Local provider: {err.reason}")
            return {"CANCELLED"}
        if not bpy.app.background:
            bpy.app.timers.register(_local_check_poll, first_interval=0.25)
        self.report({"INFO"}, "Checking the local endpoint...")
        return {"FINISHED"}


class OIKODOME_OT_open_output_folder(bpy.types.Operator):
    bl_idname = "oikodome.open_output_folder"
    bl_label = "Open output folder"
    bl_description = "Open the folder where generations are saved"

    def execute(self, context):
        path = runtime.paths().output_dir
        path.mkdir(parents=True, exist_ok=True)
        return desktop.report_open(self, desktop.open_path, path, desktop.PATH_FAILURE)


class OIKODOME_OT_copy_text(bpy.types.Operator):
    bl_idname = "oikodome.copy_text"
    bl_label = "Copy"
    bl_description = "Copy to the clipboard"
    text: StringProperty()
    what: StringProperty(default="text")

    def execute(self, context):
        context.window_manager.clipboard = self.text
        self.report({"INFO"}, f"Copied {self.what}")
        return {"FINISHED"}


class OIKODOME_OT_error_details(bpy.types.Operator):
    bl_idname = "oikodome.error_details"
    bl_label = "Error details"
    bl_description = "Show the full error message"
    local_id: StringProperty()

    @staticmethod
    def _message(rec):
        # A native review note, when the state has one, replaces the shared error.
        return (rec.meta.get("review_note") or rec.error) if rec else None

    @classmethod
    def description(cls, context, properties):
        rec = next((r for r in runtime.state.jobs_view if r.local_id == properties.local_id), None)
        return cls._message(rec) or "Show the full error message"  # hover shows the whole message

    def _rec(self):
        return next((r for r in runtime.state.jobs_view if r.local_id == self.local_id), None)

    def _text(self):
        return self._message(self._rec()) or "No error message was returned"

    def invoke(self, context, event):
        # A state that did not fail names itself, such as an unconfirmed submission.
        rec = self._rec()
        title = (rec.meta.get("error_title") if rec else None) or "Generation failed"
        return context.window_manager.invoke_props_dialog(
            self, width=460, title=title, confirm_text="Copy error"
        )

    def draw(self, context):
        text = self._text()
        col = self.layout.column(align=True)
        for line in textwrap.wrap(text, 66) or [text]:
            col.label(text=line)

    def execute(self, context):
        context.window_manager.clipboard = self._text()
        self.report({"INFO"}, "Copied error message")
        return {"FINISHED"}


class OIKODOME_OT_mcp_start(bpy.types.Operator):
    bl_idname = "oikodome.mcp_start"
    bl_label = "Start MCP server"
    bl_description = "Start the local MCP server so agents can connect to this Blender"

    def execute(self, context):

        server = mcp_service.start(by_user=True)
        if server is None:
            self.report({"ERROR"}, runtime.state.mcp_error or "Could not start")
            return {"CANCELLED"}
        self.report({"INFO"}, f"MCP server on {server.url}")
        return {"FINISHED"}


class OIKODOME_OT_mcp_stop(bpy.types.Operator):
    bl_idname = "oikodome.mcp_stop"
    bl_label = "Stop MCP server"
    bl_description = "Stop the local MCP server"

    def execute(self, context):

        mcp_service.stop(by_user=True)
        return {"FINISHED"}


class OIKODOME_OT_mcp_connect(bpy.types.Operator):
    bl_idname = "oikodome.mcp_connect"
    bl_label = "Connect"
    bl_description = (
        "Add the oikodome-blender server, with this Blender's URL, to this client's "
        "configuration file. Other servers are kept and the previous file is copied beside it first"
    )
    client: StringProperty(default="claude_code")

    def execute(self, context):
        from ..mcp import client_setup

        try:
            lines = mcp_service.connect(self.client)
        except (client_setup.SetupError, OSError, ValueError) as error:
            self.report({"ERROR"}, f"Not changed: {error}")
            return {"CANCELLED"}
        self.report({"INFO"}, lines[0])
        return {"FINISHED"}


class OIKODOME_OT_mcp_copy(bpy.types.Operator):
    bl_idname = "oikodome.mcp_copy"
    bl_label = "Copy MCP setup"
    bl_description = "Copy the connection setup for this client to the clipboard"
    kind: StringProperty(default="claude_code")

    def execute(self, context):

        text = mcp_service.client_configs().get(self.kind, "")
        context.window_manager.clipboard = text
        self.report({"INFO"}, f"Copied {self.kind.replace('_', ' ')} setup")
        return {"FINISHED"}


CLASSES = (
    OIKODOME_OT_test_local_connection,
    OIKODOME_OT_open_output_folder,
    OIKODOME_OT_copy_text,
    OIKODOME_OT_error_details,
    OIKODOME_OT_mcp_start,
    OIKODOME_OT_mcp_stop,
    OIKODOME_OT_mcp_connect,
    OIKODOME_OT_mcp_copy,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
