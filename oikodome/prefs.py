# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Add-on preferences: the user's own AI endpoint, output folder and MCP."""

import textwrap

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty

from .core.api import provider_config

PRESET_ITEMS = [(key, label, "") for key, (label, *_rest) in provider_config.PRESETS.items()]


def settings_changed(self, context):
    from .blender import runtime

    runtime.sync_catalog_context()


def local_preset_changed(self, context):
    """Fill the endpoint and model from the chosen preset, then reselect."""
    if self.local_preset != "CUSTOM":
        base_url, model, _dialect = provider_config.preset_defaults(self.local_preset)
        if base_url:
            self.local_base_url = base_url
        if model:
            self.local_model = model
    settings_changed(self, context)


class OikodomePreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    local_preset: EnumProperty(
        name="Preset",
        items=PRESET_ITEMS,
        default=provider_config.DEFAULT_PRESET,
        update=local_preset_changed,
    )
    local_base_url: StringProperty(
        name="Endpoint",
        description="Base URL of the OpenAI-compatible endpoint, ending in /v1",
        default="http://127.0.0.1:11234/v1",
        update=settings_changed,
    )
    local_model: StringProperty(
        name="Model",
        description="Model name the endpoint serves; Test connection lists what it offers",
        default="Qwen3.8-27B-MLX-oQ4e-mtp",
        update=settings_changed,
    )
    local_api_key: StringProperty(
        name="API Key (if needed)",
        subtype="PASSWORD",
        description="Most local servers need no key; public APIs do",
        default="",
        update=settings_changed,
    )
    image_api_key: StringProperty(
        name="Images API Key (if needed)",
        subtype="PASSWORD",
        description="Key for the Images API backend; Draw Things needs none",
        default="",
        update=settings_changed,
    )
    output_dir: StringProperty(
        name="Output Folder",
        subtype="DIR_PATH",
        default="~/Downloads/Oikodome",
        description="Generated files are saved here, one subfolder per kind",
    )
    mcp_port: IntProperty(name="MCP Port", default=9876, min=1024, max=65535)
    mcp_allow_python: BoolProperty(
        name="Allow connected agents to run Python",
        default=False,
        description="Off by default: connected agents keep the read and scene tools; turn on only to let them run arbitrary bpy code in this Blender",
    )
    log_level: EnumProperty(
        name="Log Level",
        items=[("INFO", "Info", ""), ("DEBUG", "Debug", "")],
        default="INFO",
        update=lambda self, context: __import__(
            __package__ + ".blender.registry", fromlist=["apply_log_level"]
        ).apply_log_level(self.log_level),
    )

    def draw(self, context):
        from .blender import runtime

        layout = self.layout
        box = layout.box()
        box.label(text="Your AI endpoint", icon="HOME")
        box.prop(self, "local_preset")
        box.prop(self, "local_base_url")
        box.prop(self, "local_model")
        box.prop(self, "local_api_key")
        box.label(text="Endpoint, model and key are saved in Blender's userpref.blend", icon="INFO")
        try:
            effective = provider_config.resolve_config(
                self.local_preset, self.local_base_url, self.local_model, self.local_api_key
            )
        except ValueError as error:
            box.label(text=str(error), icon="ERROR")
        else:
            if provider_config.endpoint_is_local(effective.base_url):
                box.label(text="Local endpoint - works with Online Access off", icon="INFO")
            else:
                box.label(text="Public endpoint - follows Blender's Online Access", icon="INFO")
                if not runtime.online():
                    box.label(text="Allow Online Access is off in System preferences", icon="ERROR")
            box.label(text=provider_config.billing_note(effective.base_url), icon="INFO")
        row = box.row(align=True)
        row.operator("oikodome.test_local_connection", text="Test connection", icon="CHECKMARK")
        if runtime.state.local_check_label:
            icon = "ERROR" if runtime.state.local_check_status == "error" else "INFO"
            for index, line in enumerate(textwrap.wrap(runtime.state.local_check_label, 70)):
                box.label(text=line, icon=icon if index == 0 else "NONE")
        box.label(text="Blockout and Prompt Spark run on this endpoint", icon="INFO")
        image_box = layout.box()
        image_box.label(text="Images", icon="IMAGE_DATA")
        image_box.prop(self, "image_api_key")
        image_box.label(
            text="Only the Images API backend uses a key; Draw Things needs none",
            icon="INFO",
        )
        layout.prop(self, "output_dir")
        box = layout.box()
        box.label(text="MCP server (agents)", icon="PLUGIN")
        box.prop(self, "mcp_port")
        box.prop(self, "mcp_allow_python")
        layout.prop(self, "log_level")


def get_prefs(context=None):
    context = context or bpy.context
    entry = context.preferences.addons.get(__package__)
    return entry.preferences if entry else None


CLASSES = (OikodomePreferences,)
