# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image results: save bytes, load them as datablocks, apply them.

Main thread only. A result file lives under the extension state dir, so a
saved job can be shown again after a restart without re-running anything.
"""

import os

import bpy

from ..core.config import ext_for_mime


def results_dir(state_dir):
    """Where finished image files live (state dir, never the install)."""
    path = state_dir / "image-results"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_result_bytes(state_dir, request_id, index, media_type, data):
    """Write one result atomically; returns its path."""
    directory = results_dir(state_dir)
    ext = ext_for_mime(media_type)
    final = directory / f"{request_id}-{index}.{ext}"
    tmp = directory / f"{request_id}-{index}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, final)
    return final


def load_image(path, name):
    """Load a file as a packed image datablock with a fake user."""
    image = bpy.data.images.load(str(path), check_existing=True)
    try:
        image.pack()
    except Exception:
        pass
    image.use_fake_user = True
    if name:
        image.name = name
    return image


def show_in_editor(context, image):
    """Show the image in the first Image Editor, if one is open."""
    screen = getattr(context, "screen", None)
    if screen is None:
        return False
    for area in screen.areas:
        if area.type != "IMAGE_EDITOR":
            continue
        area.spaces.active.image = image
        return True
    return False


def apply_as_texture(obj, image):
    """Put the image on the object's material, as its Base Color."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Select a mesh object to texture")
    material = obj.active_material
    if material is None:
        material = bpy.data.materials.new(name="Oikodome Image")
        obj.data.materials.append(material)
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(
        (node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"),
        None,
    )
    if bsdf is None:
        bsdf = tree.nodes.new(type="ShaderNodeBsdfPrincipled")
    tex = next(
        (node for node in tree.nodes if node.type == "TEX_IMAGE" and node.image == image),
        None,
    )
    if tex is None:
        tex = tree.nodes.new(type="ShaderNodeTexImage")
        tex.image = image
    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return material


def add_as_plane(context, image, name):
    """Add a textured plane at the 3D cursor, sized to the image."""
    cursor = context.scene.cursor.location
    bpy.ops.mesh.primitive_plane_add(location=cursor)
    obj = context.active_object
    obj.name = name or "Oikodome Image"
    width, height = image.size[0], image.size[1]
    if width > 0 and height > 0:
        obj.scale.x = 1.0
        obj.scale.y = height / width
    material = bpy.data.materials.new(name=f"{obj.name} Material")
    material.use_nodes = True
    tree = material.node_tree
    bsdf = next(
        (node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"),
        None,
    )
    tex = tree.nodes.new(type="ShaderNodeTexImage")
    tex.image = image
    if bsdf is not None:
        tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    obj.data.materials.append(material)
    return obj
