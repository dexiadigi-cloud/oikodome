# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image tab operators and panel: generate on Draw Things or an Images API."""

import logging
import textwrap
import time
import uuid

import bpy
from bpy.props import IntProperty, StringProperty

from ..core.api.errors import OikodomeError
from ..core.config import ext_for_mime
from ..core.jobs.store import JobState
from . import image_apply, runtime

log = logging.getLogger("oikodome")


def _set_image_key(context):
    """Hand the prefs Images API key to the session, in memory only."""
    props = context.scene.oikodome_image
    if props.backend != "IMAGES_API":
        return
    prefs = runtime.prefs()
    key = getattr(prefs, "image_api_key", "") if prefs is not None else ""
    endpoint = props.images_api_endpoint
    runtime.ensure_job_session().set_image_key(endpoint, key)


def _report_failure(operator, action, error):
    log.exception("%s failed", action)
    if isinstance(error, OikodomeError):
        operator.report({"WARNING"}, error.reason)
    else:
        operator.report({"WARNING"}, f"{action} failed ({type(error).__name__}: {error})")


def _elapsed(item):
    if not item.started:
        return ""
    return f" ({int(time.monotonic() - item.started)}s)"


def _current_results(context):
    jobs = runtime.state.image_jobs
    item = jobs.current(context.scene) if jobs is not None else None
    if item is None or item.phase != "DONE":
        return None, []
    return item, item.results


def _load_result(operator, path, name):
    try:
        image = image_apply.load_image(path, name)
    except Exception as error:
        _report_failure(operator, "Load image", error)
        return None
    return image


class OIKODOME_OT_image_generate(bpy.types.Operator):
    bl_idname = "oikodome.image_generate"
    bl_label = "Generate image"
    bl_description = "Ask for an image quote on the chosen backend, then approve it"

    def execute(self, context):
        try:
            _set_image_key(context)
            runtime.ensure_image_jobs().quote(context.scene, context)
        except Exception as error:
            _report_failure(self, "Image quote", error)
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_image_approve(bpy.types.Operator):
    bl_idname = "oikodome.image_approve"
    bl_label = "Generate image"
    bl_description = "Approve the exact image quote and generate"

    quote_id: StringProperty()
    approved_cost: StringProperty()

    def execute(self, context):
        try:
            _set_image_key(context)
            runtime.ensure_image_jobs().approve(
                self.quote_id, context.scene, approved_cost=self.approved_cost
            )
        except Exception as error:
            _report_failure(self, "Image approve", error)
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_image_cancel(bpy.types.Operator):
    bl_idname = "oikodome.image_cancel"
    bl_label = "Cancel image"
    bl_description = "Stop waiting for this image; it cannot unsend a request already sent"

    def execute(self, context):
        try:
            runtime.ensure_image_jobs().cancel(context.scene)
        except Exception as error:
            _report_failure(self, "Image cancel", error)
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_image_reference_add(bpy.types.Operator):
    bl_idname = "oikodome.image_reference_add"
    bl_label = "Add reference"
    bl_description = "Add a reference image slot"

    def execute(self, context):
        context.scene.oikodome_image.references.add()
        return {"FINISHED"}


class OIKODOME_OT_image_reference_remove(bpy.types.Operator):
    bl_idname = "oikodome.image_reference_remove"
    bl_label = "Remove reference"
    bl_description = "Remove this reference image slot"

    index: IntProperty()

    def execute(self, context):
        props = context.scene.oikodome_image
        if 0 <= self.index < len(props.references):
            props.references.remove(self.index)
        return {"FINISHED"}


class OIKODOME_OT_image_use_reference(bpy.types.Operator):
    bl_idname = "oikodome.image_use_reference"
    bl_label = "Use as reference"
    bl_description = "Stage this finished image as a reference for the next generation"

    result_index: IntProperty()

    def execute(self, context):
        from . import image_jobs

        item, results = _current_results(context)
        if item is None or not 0 <= self.result_index < len(results):
            self.report({"WARNING"}, "No finished image at that position")
            return {"CANCELLED"}
        result = results[self.result_index]
        try:
            data = open(result["path"], "rb").read()
        except OSError:
            self.report({"WARNING"}, "The finished image file is no longer on disk")
            return {"CANCELLED"}
        directory = image_jobs._staging_dir()
        suffix = result["path"].rsplit(".", 1)[-1] if "." in result["path"] else "png"
        name = f"ref-{uuid.uuid4().hex}.{suffix}"
        (directory / name).write_bytes(data)
        slot = context.scene.oikodome_image.references.add()
        slot.source = "SAVED"
        slot.staged_name = name
        slot.saved_request_id = item.request_id
        slot.saved_asset_id = result["asset_id"]
        return {"FINISHED"}


class OIKODOME_OT_image_show(bpy.types.Operator):
    bl_idname = "oikodome.image_show"
    bl_label = "Show image"
    bl_description = "Show this finished image in the Image Editor"

    result_index: IntProperty()

    def execute(self, context):
        _, results = _current_results(context)
        if not 0 <= self.result_index < len(results):
            self.report({"WARNING"}, "No finished image at that position")
            return {"CANCELLED"}
        result = results[self.result_index]
        image = _load_result(self, result["path"], f"Oikodome {result['asset_id'][:8]}")
        if image is None:
            return {"CANCELLED"}
        if not image_apply.show_in_editor(context, image):
            self.report({"INFO"}, "Image loaded; switch to the UV Editing workspace to view it")
        return {"FINISHED"}


class OIKODOME_OT_image_apply_texture(bpy.types.Operator):
    bl_idname = "oikodome.image_apply_texture"
    bl_label = "Apply as texture"
    bl_description = "Put this finished image on the active mesh object as its Base Color"

    result_index: IntProperty()

    def execute(self, context):
        _, results = _current_results(context)
        if not 0 <= self.result_index < len(results):
            self.report({"WARNING"}, "No finished image at that position")
            return {"CANCELLED"}
        result = results[self.result_index]
        image = _load_result(self, result["path"], f"Oikodome {result['asset_id'][:8]}")
        if image is None:
            return {"CANCELLED"}
        try:
            image_apply.apply_as_texture(context.active_object, image)
        except Exception as error:
            _report_failure(self, "Apply as texture", error)
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_image_add_plane(bpy.types.Operator):
    bl_idname = "oikodome.image_add_plane"
    bl_label = "Add as plane"
    bl_description = "Add this finished image as a textured plane at the 3D cursor"

    result_index: IntProperty()

    def execute(self, context):
        _, results = _current_results(context)
        if not 0 <= self.result_index < len(results):
            self.report({"WARNING"}, "No finished image at that position")
            return {"CANCELLED"}
        result = results[self.result_index]
        image = _load_result(self, result["path"], f"Oikodome {result['asset_id'][:8]}")
        if image is None:
            return {"CANCELLED"}
        try:
            name = f"Oikodome {result['asset_id'][:8]}"
            image_apply.add_as_plane(context, image, name)
        except Exception as error:
            _report_failure(self, "Add as plane", error)
            return {"CANCELLED"}
        self.report({"INFO"}, f"Added plane {name} at the 3D cursor")
        try:
            bpy.ops.view3d.view_selected()
        except Exception:
            pass
        return {"FINISHED"}


class OIKODOME_OT_image_show_saved(bpy.types.Operator):
    bl_idname = "oikodome.image_show_saved"
    bl_label = "Show saved image"
    bl_description = "Show a saved image job's first image in the Image Editor"

    request_id: StringProperty()
    asset_id: StringProperty()
    media_type: StringProperty()

    def execute(self, context):
        state_dir = runtime.paths().state_dir
        ext = ext_for_mime(self.media_type)
        source = state_dir / "local-provider" / "local-assets" / f"{self.asset_id}.{ext}"
        if not source.exists():
            self.report({"WARNING"}, "The saved image file is no longer on disk")
            return {"CANCELLED"}
        try:
            data = source.read_bytes()
        except OSError:
            self.report({"WARNING"}, "The saved image file could not be read")
            return {"CANCELLED"}
        path = image_apply.save_result_bytes(state_dir, self.request_id, 0, self.media_type, data)
        image = _load_result(self, str(path), f"Oikodome {self.asset_id[:8]}")
        if image is None:
            return {"CANCELLED"}
        if not image_apply.show_in_editor(context, image):
            self.report({"INFO"}, "Image loaded; switch to the UV Editing workspace to view it")
        return {"FINISHED"}


def _image_next_step(item, endpoint=None):
    """Next step after a failed image action, from the saved job state.

    Read-only: drawing never creates the store, so an unknown record
    means the job is not in this store, and the safe step is a fresh try.
    A known public endpoint adds a local-setup hint to the fresh-try
    step, never to the resolve-first step.
    """
    from ..core.api import provider_config

    store = getattr(runtime.state, "job_store", None)
    if store is not None and getattr(item, "request_id", ""):
        try:
            record = store.get(item.request_id)
        except Exception:
            record = None
        if record is not None and record.state in {JobState.SUBMITTING, JobState.UNCERTAIN}:
            return "Resolve the saved job in Jobs before running again."
    step = "Run Generate again for a fresh try."
    if endpoint is not None:
        try:
            public = not provider_config.endpoint_is_local(endpoint)
        except Exception:
            public = False
        if public:
            step += " Try the local setup instead."
    return step


def draw_image_status(layout, scene):
    from . import image_jobs

    jobs = runtime.state.image_jobs
    item = jobs.current(scene) if jobs is not None else None
    if item is None:
        return
    if item.phase == "READY":
        from .image_jobs import binding

        row = layout.row()
        row.enabled = binding(scene) == item.binding
        try:
            from ..core.api import provider_config

            billed_externally = not provider_config.endpoint_is_local(
                image_jobs.endpoint_of(item.binding)
            )
        except Exception:
            billed_externally = True
        button_text = (
            "Generate image (endpoint bills externally)"
            if billed_externally
            else "Generate image (free - your endpoint)"
        )
        op = row.operator(
            "oikodome.image_approve",
            text=button_text,
            icon="PLAY",
        )
        op.quote_id, op.approved_cost = item.identifier, item.cost
    elif item.phase == "QUOTING":
        layout.label(text="Asking your endpoint..." + _elapsed(item), icon="TIME")
        layout.operator("oikodome.image_cancel", text="Cancel", icon="X")
    elif item.phase in {"SUBMITTING", "POLLING", "LISTING", "READING"}:
        labels = {
            "SUBMITTING": "Sending image request...",
            "POLLING": "Model painting image...",
            "LISTING": "Collecting image...",
            "READING": "Reading image...",
        }
        layout.label(text=labels[item.phase] + _elapsed(item), icon="TIME")
        layout.operator("oikodome.image_cancel", text="Cancel", icon="X")
    elif item.phase == "DONE":
        layout.label(
            text=f"{len(item.results)} image(s) ready.",
            icon="CHECKMARK",
        )
        results_box = layout.box()
        for index, _result in enumerate(item.results):
            row = results_box.row(align=True)
            row.label(text=f"Image {index + 1}", icon="IMAGE_DATA")
            for bl_idname, text in (
                ("oikodome.image_show", "Show"),
                ("oikodome.image_apply_texture", "Texture"),
                ("oikodome.image_add_plane", "Plane"),
                ("oikodome.image_use_reference", "Use as reference"),
            ):
                op = row.operator(bl_idname, text=text)
                op.result_index = index
    elif item.phase == "ERROR":
        if item.error in {image_jobs.CANCELED, image_jobs.USER_CANCELED}:
            for index, line in enumerate(textwrap.wrap(item.error, 32)):
                layout.label(text=line, icon="INFO" if index == 0 else "NONE")
            return
        layout.label(text="Image needs review", icon="ERROR")
        cause = getattr(item, "error", "") or "Image stopped"
        for index, line in enumerate(textwrap.wrap(cause, 32)):
            layout.label(text=line, icon="ERROR" if index == 0 else "NONE")
        try:
            endpoint = image_jobs.endpoint_of(item.binding)
        except Exception:
            endpoint = None
        for index, line in enumerate(textwrap.wrap(_image_next_step(item, endpoint), 32)):
            layout.label(text=line, icon="INFO" if index == 0 else "NONE")
        if getattr(item, "request_id", ""):
            layout.operator(
                "oikodome.inspect_saved_jobs", text="Inspect saved jobs", icon="VIEWZOOM"
            )
        else:
            layout.label(text="Check inputs and request a new price")


def _saved_image_rows():
    """Newest saved image jobs, read-only: drawing never creates the store."""
    store = getattr(runtime.state, "job_store", None)
    if store is None:
        return []
    try:
        records = store.records()
    except Exception:
        return []
    rows = []
    for record in records:
        if record.intent.operation != "image" or not record.results:
            continue
        first = record.results[0].asset
        rows.append(
            (
                record.intent.request_id,
                first.asset_id,
                getattr(first, "media_type", "image/png"),
                record.claimed_at or "",
            )
        )
    rows.sort(key=lambda row: row[3], reverse=True)
    return rows[:5]


def draw_image_tab(layout, context):
    """Generate images on Draw Things or an Images API, then apply them."""
    from ..core.api import provider_config

    props = context.scene.oikodome_image
    box = layout.box()
    box.label(text="Generate image", icon="IMAGE_DATA")
    box.prop(props, "backend", text="")
    if props.backend == "DRAWTHINGS":
        box.prop(
            props,
            "drawthings_endpoint",
            text="",
            placeholder="http://127.0.0.1:7860",
        )
        endpoint = props.drawthings_endpoint
    else:
        box.prop(
            props,
            "images_api_endpoint",
            text="",
            placeholder="https://api.openai.com",
        )
        endpoint = props.images_api_endpoint
    box.label(text=provider_config.billing_note(endpoint), icon="INFO")
    box.prop(
        props,
        "model",
        text="",
        placeholder="Draw Things checkpoint, blank for current; API model id",
    )
    box.prop(props, "prompt", text="", placeholder="describe the image...")
    box.prop(props, "negative_prompt", text="", placeholder="what to leave out (Draw Things only)")
    row = box.row(align=True)
    row.prop(props, "width", text="W")
    row.prop(props, "height", text="H")
    row = box.row(align=True)
    row.prop(props, "steps")
    row.prop(props, "cfg")
    row.prop(props, "sampler", text="")
    row = box.row(align=True)
    row.prop(props, "seed")
    row.prop(props, "count")
    row.prop(props, "denoising")
    refs = box.box()
    refs.label(text="References", icon="IMAGE_DATA")
    for index, slot in enumerate(props.references):
        slot_row = refs.row(align=True)
        slot_row.prop(slot, "source", text="")
        if slot.source == "FILE":
            slot_row.prop(slot, "path", text="")
        elif slot.source == "SAVED":
            slot_row.label(text=f"Saved image {slot.saved_asset_id[:8]}")
        else:
            slot_row.label(text="Captured when you generate")
        op = slot_row.operator("oikodome.image_reference_remove", text="", icon="X")
        op.index = index
    refs.operator("oikodome.image_reference_add", text="Add reference", icon="ADD")
    box.operator("oikodome.image_generate", text="Generate image", icon="RENDER_STILL")
    draw_image_status(layout, context.scene)
    saved = _saved_image_rows()
    if saved:
        saved_box = layout.box()
        saved_box.label(text="Saved images", icon="IMAGE_DATA")
        for request_id, asset_id, media_type, _ in saved:
            row = saved_box.row(align=True)
            row.label(text=f"Image {request_id[:8]}", icon="IMAGE_DATA")
            op = row.operator("oikodome.image_show_saved", text="Show")
            op.request_id, op.asset_id, op.media_type = request_id, asset_id, media_type
    layout.label(
        text="Generate an image, then show it, texture with it, or add it as a plane.",
        icon="INFO",
    )


CLASSES = (
    OIKODOME_OT_image_generate,
    OIKODOME_OT_image_approve,
    OIKODOME_OT_image_cancel,
    OIKODOME_OT_image_reference_add,
    OIKODOME_OT_image_reference_remove,
    OIKODOME_OT_image_use_reference,
    OIKODOME_OT_image_show,
    OIKODOME_OT_image_apply_texture,
    OIKODOME_OT_image_add_plane,
    OIKODOME_OT_image_show_saved,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
