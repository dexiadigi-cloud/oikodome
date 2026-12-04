# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene-level property groups: one lane state per generation lane, schema-driven parameter values."""

import time

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from ..core.scene import panorama_contract
from ..core.scene.mesh_edit_policy import EDIT3D_TASKS
from . import runtime

# Lane tabs. Edit 3D lives under the 3D tab (its "Edit" mode); Jobs, Generations and Agents are panels, not tabs.
# A saved blend stores the tab as its item index, so new tabs are appended: never insert or reorder.
LANE_ITEMS = [
    ("image", "Image", "Text and reference images to images"),
    ("video", "Video", "Text, images or a Blender playblast to video"),
    (
        "3d",
        "3D",
        "Text or images to 3D models; Edit mode runs Oikodome's 3D tools on the selected mesh",
    ),
    ("material", "Materials", "PBR materials with Patina"),
    ("audio", "Audio", "Speech, music and sound effects; results can go on the sequencer"),
    (
        "render_image",
        "Render Image",
        "Render the viewport or the camera view as a finished still: capture + optional style images + look prompt",
    ),
    (
        "render_video",
        "Render Video",
        "Render a playblast of the timeline as a finished clip: captured video + optional images + look prompt",
    ),
    (
        "blockout",
        "Blockout",
        "Prompt to Blockout: design a greybox of a whole scene from a description, then refine or replace it with generated 3D assets",
    ),
    ("panorama", "Environment", "360 panoramas and HDRIs for the scene World"),
]
TAB_ICON = {
    "image": "image",
    "video": "video",
    "3d": "3d",
    "material": "image",
    "audio": "audio",
    "render_image": "image",
    "render_video": "video",
    "blockout": "3d",
    "panorama": "image",
}
# Every lane a request can be built for (the tabs plus edit3d, reached through the 3D tab's Edit mode).
GENERATION_LANES = (
    "image",
    "video",
    "3d",
    "material",
    "audio",
    "render_image",
    "render_video",
    "edit3d",
    "panorama",
)
LANE_ATTR = {
    "image": "image",
    "video": "video",
    "3d": "three_d",
    "material": "material",
    "audio": "audio",
    "render_image": "render_image",
    "render_video": "render_video",
    "edit3d": "edit3d",
    "panorama": "panorama",
}
ATTR_LANE = {attr: lane for lane, attr in LANE_ATTR.items()}
REFERENCE_SOURCES = [
    ("FILE", "File", "An image, video, audio or 3D file on disk"),
    (
        "VIEWPORT",
        "Viewport still",
        "Capture the active 3D viewport as an image when you choose Upload reference",
    ),
    (
        "CAMERA",
        "Camera still",
        "Render the scene camera view as an image when you choose Upload reference",
    ),
    (
        "VIEWPORT_CLIP",
        "Viewport clip",
        "Playblast the active viewport over the timeline when you choose Upload reference",
    ),
    (
        "CAMERA_CLIP",
        "Camera clip",
        "Playblast the scene camera over the timeline when you choose Upload reference",
    ),
    ("RENDER", "Render Result", "The latest render result"),
    ("ASSET", "Oikodome asset", "An asset already in your Oikodome project"),
    (
        "MESH",
        "Selected mesh",
        "Export the selected mesh objects as GLB when you choose Upload reference",
    ),
]
CAPTURE_SOURCES = ("VIEWPORT", "CAMERA", "VIEWPORT_CLIP", "CAMERA_CLIP")
CLIP_SOURCES = ("VIEWPORT_CLIP", "CAMERA_CLIP")
ADDABLE_SOURCES = [
    item for item in REFERENCE_SOURCES if item[0] not in ("ASSET", "MESH")
]  # asset ids come from the MCP tools, the mesh from the selection
# The sources that make sense for a file input, by its kind. A 3D input (a character mesh) takes the selected scene
# mesh or an uploaded model, never an image capture; an image input takes stills, a video input takes clips.
_SOURCES_BY_KIND = {
    "3d": ("FILE",),  # the selection has its own explicit upload control
    "image": ("FILE", "RENDER", "VIEWPORT", "CAMERA"),
    "video": ("FILE", "VIEWPORT_CLIP", "CAMERA_CLIP"),
    "audio": ("FILE",),
}


def addable_sources_for(kind):
    """Reference sources offered for a file input of this kind, as (id, label, description) tuples."""
    wanted = _SOURCES_BY_KIND.get((kind or "image").lower(), _SOURCES_BY_KIND["image"])
    by_id = {item[0]: item for item in REFERENCE_SOURCES}
    return [by_id[s] for s in wanted if s in by_id]


EDIT3D_TASK_ITEMS = [
    (task_id, label, description) for task_id, label, description, _models in EDIT3D_TASKS
]
THREE_D_MODES = [
    ("TEXT", "Text", "Describe the object"),
    ("IMAGE", "Image", "One reference image"),
    ("MULTI", "Multi-view", "Several views of the same object"),
    ("EDIT", "Edit", "Remesh, retexture, unwrap, rig, animate or split the selected mesh"),
]
# Environment modes, each listing only its verified panorama contract models. A
# saved blend stores the mode and size as item indexes: append, never reorder.
PANORAMA_MODES = [
    (mode, panorama_contract.MODE_LABELS[mode], panorama_contract.MODE_DESCRIPTIONS[mode])
    for mode in panorama_contract.PANORAMA_MODES
]
PANORAMA_SIZES = [
    (f"{width}x{height}", f"{width} x {height}", f"A {width} x {height} pixel 2:1 panorama")
    for width, height in panorama_contract.SIZE_PRESETS
]


def panorama_size(scene):
    """The chosen 2:1 size preset as (width, height)."""
    width, height = scene.oikodome.panorama_size.split("x")
    return int(width), int(height)


_T0 = time.monotonic()
_lane_items_cache = []


def clock():
    """Seconds since the add-on loaded. Blender FloatProperty is 32-bit: an epoch timestamp (1.8e9) would round to
    the nearest 128 s and make debounce comparisons fail at random, so timers stored on properties use this small clock."""
    return time.monotonic() - _T0


def mark_estimate_dirty(lane_state):
    lane_state.estimate_state = "PENDING"
    lane_state.estimate_dirty_at = clock()
    lane_state.estimate_key = ""  # a quote already in flight belongs to the previous form


def lane_of(lane_state):
    """Lane name derived from where the state lives on the scene, so drawing never has to write it."""
    try:
        path = lane_state.path_from_id()
    except (ValueError, AttributeError):
        return lane_state.lane or "image"
    attr = path.rsplit(".", 1)[-1]
    return ATTR_LANE.get(attr, lane_state.lane or "image")


def effective_lane(scene, lane=None):
    """The lane whose form `lane` (default: the visible tab) prices and submits.

    The 3D tab in Edit mode drives the edit3d lane. The pricing pump, the sidebar and Settings
    forms, the composer and the Generate operator share this rule.
    """
    lane = scene.oikodome.lane if lane is None else lane
    if lane == "3d" and scene.oikodome.three_d_mode == "EDIT":
        return "edit3d"
    return lane


def form_tab(lane):
    """The tab that shows `lane`'s form: the inverse of effective_lane (Edit 3D is the 3D tab)."""
    return "3d" if lane == "edit3d" else lane


def active_lane(scene):
    """The lane the visible form builds requests for: the 3D tab in Edit mode drives the edit3d lane."""
    return effective_lane(scene)


def _lane_items(self, context):
    """Lane tabs with Oikodome's modality icons when the icon set is loaded (kept alive in a module list for Blender)."""
    global _lane_items_cache
    try:
        from . import icons

        icon_for = icons.icon
    except ImportError:
        icon_for = None
    items = []
    for index, (ident, name, desc) in enumerate(LANE_ITEMS):
        value = icon_for(TAB_ICON.get(ident, "image")) if icon_for else 0
        items.append((ident, name, desc, value, index) if value else (ident, name, desc))
    if items != _lane_items_cache:
        _lane_items_cache = items
    return _lane_items_cache


def _param_items(self, context):
    key = ("param", self.model_id, self.name)
    cached = runtime.state.enum_cache.get(key)
    if cached:
        return cached
    # Cache miss: the params were restored from a saved .blend before sync_params re-ran, so the in-memory enum cache
    # is empty and the dropdown would show "Loading..." forever. Rebuild the choices from the schema on the spot
    # (draw-safe: it reads the record and writes only the plain enum-cache dict, never ID data).
    from . import generation

    schema = generation.schema_for(self.model_id)
    spec = schema.by_name(self.name) if schema is not None else None
    if spec is not None and spec.allowed_values and spec.ptype != "string_array":
        options = [
            (str(v), spec.label_for(v), spec.description)
            for v in spec.allowed_values
            if str(v) != ""
        ]
        if options:
            runtime.set_enum_items(key, options)
            return runtime.state.enum_cache[key]
    return runtime.enum_items(key)


def _find_lane_state(context, lane, item=None):
    """The lane state an edited form item belongs to: its own scene, else the context's.

    A default applied to another scene's form must not reprice the visible one.
    """
    scene = getattr(item, "id_data", None)
    if not isinstance(scene, bpy.types.Scene):
        scene = getattr(context, "scene", None) or bpy.context.scene
    if scene is None or not lane:
        return None
    return scene.oikodome.lane_state(lane)


def clamp_param(item, assign=setattr):
    """Keep both numeric fields inside the item's schema range."""
    if not item.has_range:
        return
    if item.float_value < item.fmin:
        assign(item, "float_value", item.fmin)
    elif item.float_value > item.fmax:
        assign(item, "float_value", item.fmax)
    if item.int_value < int(item.fmin):
        assign(item, "int_value", int(item.fmin))
    elif item.int_value > int(item.fmax):
        assign(item, "int_value", int(item.fmax))


def _on_param_update(self, context):
    clamp_param(self)
    lane_state = _find_lane_state(context, self.lane, self)
    if lane_state is not None:
        mark_estimate_dirty(lane_state)


class OikodomeParamValue(bpy.types.PropertyGroup):
    name: StringProperty()
    model_id: StringProperty()
    lane: StringProperty()
    ptype: StringProperty()
    label: StringProperty()
    str_value: StringProperty(update=_on_param_update)
    int_value: IntProperty(update=_on_param_update)
    float_value: FloatProperty(update=_on_param_update, precision=3)
    bool_value: BoolProperty(update=_on_param_update)
    enum_value: EnumProperty(items=_param_items, update=_on_param_update)
    multi_value: StringProperty(description="Comma separated selection for list parameters")
    enabled: BoolProperty(default=True, update=_on_param_update)
    fmin: FloatProperty(default=-1e9)
    fmax: FloatProperty(default=1e9)
    has_range: BoolProperty(default=False)


# The RNA default of every LoRA strength field (the form's and the picker's), which
# Blender's Reset to Default Value (Backspace over the field) assigns. No base
# declares it: each update replaces it with the LoRA's starting strength instead
# of a 0.0 that would switch the LoRA off. A power of two, so 32-bit storage keeps
# it exact.
STRENGTH_RESET = -(2.0**100)


def _reset_strength(lane_state, item):
    """The strength a reset trained item gets: its current value, bounded to its range."""
    return min(max(item.scale, item.fmin), item.fmax)


def _on_trained_update(self, context):
    if self.has_scale:
        if self.scale == STRENGTH_RESET:
            # This assignment runs the callback once more, which bounds it and reprices.
            self.scale = _reset_strength(_find_lane_state(context, self.lane, self), self)
            return
        value = min(max(self.scale, self.fmin), self.fmax)
        if value != self.scale:
            self.scale = value  # this assignment runs the callback once more, within bounds
            return
    lane_state = _find_lane_state(context, self.lane, self)
    if lane_state is not None:
        mark_estimate_dirty(lane_state)


class OikodomeTrainedSlot(bpy.types.PropertyGroup):
    """One trained model chosen for a lane's base model (#97).

    Only its identity and strength are saved; the routing is derived again from
    the base's REST schema at every request, and the quote reads it fresh.
    """

    model_id: StringProperty()
    name: StringProperty()
    kind: StringProperty(description="lora or composition")
    lane: StringProperty()
    scale: FloatProperty(
        name="Strength",
        description="LoRA strength, within the range the base model declares",
        default=STRENGTH_RESET,
        precision=2,
        step=5,
        update=_on_trained_update,
    )
    has_scale: BoolProperty(default=False)
    fmin: FloatProperty(default=0.0)
    fmax: FloatProperty(default=0.0)


class OikodomeReference(bpy.types.PropertyGroup):
    param_name: StringProperty()
    source: EnumProperty(items=REFERENCE_SOURCES, default="FILE")
    filepath: StringProperty(subtype="FILE_PATH")
    asset_id: StringProperty()
    label: StringProperty()


def _model_items(self, context):
    return runtime.enum_items(("models", lane_of(self)))


def _on_model_change(self, context):
    if self.model_id and self.model_id != "NONE":
        self.model_key = self.model_id


def _on_prompt_update(self, context):
    mark_estimate_dirty(self)


def _on_first_frame_path(self, context):
    mark_estimate_dirty(self)


def _on_match_timeline(self, context):
    mark_estimate_dirty(self)


def _on_mode_change(self, context):
    mark_estimate_dirty(self)


def _on_task_change(self, context):
    mark_estimate_dirty(self)


def _on_panorama_mode_change(self, context):
    mark_estimate_dirty(self.panorama)


def _on_panorama_size_change(self, context):
    mark_estimate_dirty(self.panorama)


class OikodomeLaneState(bpy.types.PropertyGroup):
    lane: StringProperty()
    model_id: EnumProperty(name="Model", items=_model_items, update=_on_model_change)
    model_key: StringProperty(
        description="Chosen model id, the source of truth that survives catalog changes"
    )
    prompt: StringProperty(name="Prompt", description="What to generate", update=_on_prompt_update)
    prompt_rows: IntProperty(
        name="Prompt height",
        description="Drag to make the prompt box taller",
        default=1,
        min=1,
        max=8,
    )
    params: CollectionProperty(type=OikodomeParamValue)
    references: CollectionProperty(type=OikodomeReference)
    trained: CollectionProperty(type=OikodomeTrainedSlot)
    estimate_state: EnumProperty(
        items=[
            ("IDLE", "Idle", ""),
            ("PENDING", "Pending", ""),
            ("READY", "Ready", ""),
            ("ERROR", "Error", ""),
            ("UNAVAILABLE", "Unavailable", ""),
        ],
        default="IDLE",
    )
    estimate_cu: FloatProperty(default=-1.0)
    estimate_dirty_at: FloatProperty(default=0.0)
    estimate_key: StringProperty()
    estimate_error: StringProperty()
    estimate_partial: BoolProperty(
        default=False, description="The quote excludes references that are not uploaded yet"
    )
    last_error: StringProperty()
    match_timeline: BoolProperty(
        name="Match timeline",
        default=True,
        description="Link model and camera-path duration settings; uploaded clips remain unchanged",
        update=_on_match_timeline,
    )
    force_solid: BoolProperty(
        name="Grey clay capture",
        default=False,
        description="Capture with solid single-colour shading so the model reads shapes and motion, not materials",
    )
    capture_source: EnumProperty(
        name="Source",
        items=[
            ("VIEWPORT", "Viewport", "The active 3D viewport, as you see it"),
            ("CAMERA", "Scene camera", "The scene camera view"),
        ],
        default="CAMERA",
        update=_on_prompt_update,
    )
    # Render lanes
    spark_enabled: BoolProperty(
        name="Write the look with Prompt Spark",
        default=True,
        description="Request a separate look price from uploaded images; approve it before pricing the render, or turn this off for the photoreal default",
        update=_on_prompt_update,
    )
    spark_look: StringProperty(description="The look Prompt Spark wrote for the last generation")
    render_style_open: BoolProperty(
        name="Rendering Style",
        default=True,
        description="Show the look, style images and first frame",
    )
    first_frame_path: StringProperty(
        name="First frame",
        description="Choose an image to upload as the first frame of the video",
        subtype="FILE_PATH",
        update=_on_first_frame_path,
    )
    use_first_frame: BoolProperty(
        name="Use as first frame",
        default=True,
        description="Include the chosen uploaded image as the video first frame",
        update=_on_prompt_update,
    )
    # Edit 3D
    source_object: StringProperty(description="Name of the mesh object sent to the 3D tool")
    concept_path: StringProperty()  # kept for scenes saved with 0.5.x
    concept_job: StringProperty()


class OikodomeSceneProps(bpy.types.PropertyGroup):
    lane: EnumProperty(name="Lane", items=_lane_items)
    three_d_mode: EnumProperty(
        name="Input", items=THREE_D_MODES, default="TEXT", update=_on_mode_change
    )
    edit3d_task: EnumProperty(
        name="Task", items=EDIT3D_TASK_ITEMS, default="RETEXTURE", update=_on_task_change
    )
    image: PointerProperty(type=OikodomeLaneState)
    video: PointerProperty(type=OikodomeLaneState)
    three_d: PointerProperty(type=OikodomeLaneState)
    material: PointerProperty(type=OikodomeLaneState)
    audio: PointerProperty(type=OikodomeLaneState)
    render_image: PointerProperty(type=OikodomeLaneState)
    render_video: PointerProperty(type=OikodomeLaneState)
    edit3d: PointerProperty(type=OikodomeLaneState)
    panorama: PointerProperty(type=OikodomeLaneState)
    panorama_mode: EnumProperty(
        name="Mode", items=PANORAMA_MODES, default="GENERATE", update=_on_panorama_mode_change
    )
    panorama_size: EnumProperty(
        name="Size",
        items=PANORAMA_SIZES,
        default=PANORAMA_SIZES[0][0],
        description="The 2:1 output size; free sizes are not offered",
        update=_on_panorama_size_change,
    )
    show_cloud_history: BoolProperty(
        name="Cloud history",
        default=True,
        description="List the project's generations made elsewhere (web app, agents, other machines)",
    )

    def lane_state(self, lane=None):
        lane = lane or self.lane
        attr = LANE_ATTR.get(lane)
        if attr is None:
            return None
        return getattr(self, attr)


def _blockout_scene_types(self, context):
    from ..core.scene import blockout

    return [(k, label, desc) for k, label, desc in blockout.SCENE_TYPES]


def _blockout_scales(self, context):
    from ..core.scene import blockout

    return [(k, label, desc) for k, label, desc in blockout.SCALES]


class OikodomeBlockoutProps(bpy.types.PropertyGroup):
    prompt: StringProperty(
        name="Scene",
        description="Describe the scene to block out, e.g. 'a medieval market square: a central well, a stone gate, stalls around the edge, a watchtower'",
    )
    scene_type: EnumProperty(
        name="Type",
        items=_blockout_scene_types,
        description="What kind of scene, to steer the layout",
    )
    scale: EnumProperty(
        name="Scale", items=_blockout_scales, description="The overall size, to steer the layout"
    )
    orientation: StringProperty(
        name="Orientation",
        description="Fixed orientation recorded at design time, e.g. 'north wall at +Y, gate faces south'; Refine respects it",
    )
    refine: StringProperty(
        name="Refine",
        description="A change to apply to the current blockout, e.g. 'add a second floor', 'make the tower taller', 'more stalls on the left'",
    )
    plan_json: StringProperty(description="The current blockout plan as JSON (internal)")
    built_plan_hash: StringProperty(description="Fingerprint of the plan last built (internal)")
    built_collection: PointerProperty(type=bpy.types.Collection, options={"HIDDEN"})


IMAGE_BACKEND_ITEMS = [
    ("DRAWTHINGS", "Draw Things (local)", "A Draw Things server on this machine"),
    ("IMAGES_API", "Images API", "An OpenAI-compatible images endpoint"),
]

IMAGE_REFERENCE_SOURCES = [
    ("FILE", "File", "An image file on disk"),
    (
        "VIEWPORT",
        "Viewport still",
        "Capture the active 3D viewport as an image when you generate",
    ),
    (
        "CAMERA",
        "Camera still",
        "Render the scene camera view as an image when you generate",
    ),
    (
        "SAVED",
        "Saved image",
        "An earlier Oikodome image result, staged when you chose it",
    ),
]


class OikodomeImageReference(bpy.types.PropertyGroup):
    source: EnumProperty(name="Source", items=IMAGE_REFERENCE_SOURCES, default="FILE")
    path: StringProperty(name="File", subtype="FILE_PATH")
    saved_request_id: StringProperty(description="Saved image job (internal)")
    saved_asset_id: StringProperty(description="Saved image asset (internal)")
    staged_name: StringProperty(description="Staged reference file name (internal)")


class OikodomeImageProps(bpy.types.PropertyGroup):
    backend: EnumProperty(name="Backend", items=IMAGE_BACKEND_ITEMS, default="DRAWTHINGS")
    drawthings_endpoint: StringProperty(
        name="Draw Things endpoint",
        description="Draw Things server on this machine",
        default="http://127.0.0.1:7860",
    )
    images_api_endpoint: StringProperty(
        name="Images endpoint",
        description="Base URL of the images endpoint, ending in /v1",
        default="https://api.openai.com",
    )
    model: StringProperty(
        name="Model",
        description="Draw Things checkpoint, or the images model id; blank means the Draw Things current model",
    )
    prompt: StringProperty(
        name="Prompt",
        description="Describe the image to generate",
    )
    negative_prompt: StringProperty(
        name="Negative prompt",
        description="What to leave out (Draw Things only)",
    )
    width: IntProperty(name="Width", default=1024, min=64, max=4096)
    height: IntProperty(name="Height", default=1024, min=64, max=4096)
    steps: IntProperty(name="Steps", default=8, min=1, max=150)
    cfg: FloatProperty(name="Guidance", default=1.0, min=0.0, max=30.0)
    sampler: StringProperty(
        name="Sampler",
        description="Draw Things sampler name; blank means the server default",
    )
    seed: IntProperty(name="Seed", default=-1, description="-1 means a random seed")
    count: IntProperty(name="Count", default=1, min=1, max=4)
    denoising: FloatProperty(
        name="Denoising strength",
        default=0.7,
        min=0.0,
        max=1.0,
        description="How much an edit changes the reference image",
    )
    references: CollectionProperty(type=OikodomeImageReference)


CLASSES = (
    OikodomeParamValue,
    OikodomeTrainedSlot,
    OikodomeReference,
    OikodomeLaneState,
    OikodomeSceneProps,
    OikodomeBlockoutProps,
    OikodomeImageReference,
    OikodomeImageProps,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.oikodome = PointerProperty(type=OikodomeSceneProps)
    bpy.types.Scene.oikodome_blockout = PointerProperty(type=OikodomeBlockoutProps)
    bpy.types.Scene.oikodome_image = PointerProperty(type=OikodomeImageProps)


def unregister():
    del bpy.types.Scene.oikodome_image
    del bpy.types.Scene.oikodome_blockout
    del bpy.types.Scene.oikodome
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
