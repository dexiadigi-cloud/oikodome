# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prompt to Blockout: turn a scene description into a structured greybox plan and back. No bpy, so it is testable.

An element is a primitive (box, cylinder, plane, wedge, cone, sphere) with a position, size, yaw and a semantic
category that decides its greybox colour and which sub-collection it lands in. The Oikodome LLM writes the plan as
JSON; parse_plan tolerates the usual noise and clamps every value so a bad answer can never place a runaway shape."""

import json
import re
import zlib

MAX_ELEMENTS = 200
MIN_SIZE, MAX_SIZE = 0.02, 500.0
MAX_COORD = 2000.0

PRIMITIVES = ("box", "cylinder", "plane", "wedge", "cone", "sphere")

# semantic categories: label + a readable greybox colour (linear-ish RGB, alpha 1). A wall reads grey, vegetation
# green, a light yellow, so the blockout is legible without modelling anything.
CATEGORIES = {
    "floor": ("Floor", (0.62, 0.62, 0.64)),
    "wall": ("Wall", (0.78, 0.78, 0.80)),
    "structure": ("Structure", (0.55, 0.62, 0.72)),
    "prop": ("Prop", (0.85, 0.62, 0.35)),
    "furniture": ("Furniture", (0.70, 0.52, 0.38)),
    "vegetation": ("Vegetation", (0.42, 0.62, 0.40)),
    "vehicle": ("Vehicle", (0.75, 0.40, 0.40)),
    "water": ("Water", (0.40, 0.60, 0.78)),
    "light": ("Light", (0.90, 0.82, 0.45)),
    "figure": ("Figure", (0.85, 0.55, 0.75)),
    "other": ("Other", (0.66, 0.66, 0.66)),
}
DEFAULT_CATEGORY = "other"

# One colour per character: a figure's colour comes from its name, so
# the same character keeps its colour across design and refine while
# different characters usually differ. crc32, never hash(): the result
# must be identical on every run and every machine.
FIGURE_COLORS = (
    (0.80, 0.30, 0.30),
    (0.85, 0.55, 0.20),
    (0.85, 0.75, 0.25),
    (0.35, 0.65, 0.35),
    (0.25, 0.65, 0.65),
    (0.35, 0.50, 0.85),
    (0.60, 0.40, 0.80),
    (0.85, 0.45, 0.65),
)


def figure_color(name):
    """The viewport colour for one named figure stand-in."""
    key = (name or "").strip().lower().encode("utf-8")
    return FIGURE_COLORS[zlib.crc32(key) % len(FIGURE_COLORS)]


SCENE_TYPES = (
    ("exterior", "Exterior", "An outdoor scene: a square, a street, a courtyard"),
    ("interior", "Interior", "An indoor scene: a room, a hall, a shop"),
    ("level", "Game level", "A playable level layout: paths, cover, arenas, spawn points"),
    ("nature", "Nature", "A natural environment: terrain, rocks, trees, water"),
    ("architecture", "Architecture", "A building or structure: facades, floors, stairs"),
)
SCALES = (
    ("human", "Human", "Human scale, a few metres across"),
    ("room", "Room", "A single room or shop"),
    ("building", "Building", "A whole building or plot"),
    ("district", "District", "A block, street or district"),
)


def instruction(prompt, scene_type="exterior", scale="human", previous=None, orientation=""):
    """The LLM instruction. When `previous` (a plan) is given, it is a refinement of that plan."""
    kind = dict((k, v) for k, v, _ in SCENE_TYPES).get(scene_type, "scene")
    span = dict((k, v) for k, v, _ in SCALES).get(scale, "human")
    head = (
        "You design a 3D blockout (greybox) for a game or film scene, as a level designer would before modelling. "
        f"Kind: {kind}. Scale: {span}. Output ONLY a JSON array, no prose, no code fence. Each element is "
        '{"name": "<short label>", "category": "<one of floor|wall|structure|prop|furniture|vegetation|vehicle|water|light|figure|other>", '
        '"primitive": "<one of box|cylinder|plane|wedge|cone|sphere>", "position": [x, y, z], "size": [x, y, z], '
        '"rotation": <yaw degrees>, "group": "<sub-group label, e.g. Buildings>"} in metres, Z up, ground at z = 0 so a '
        "shape resting on the ground has position z = size_z / 2. Use a plane or a thin box for floors and walls, a "
        "cylinder for pillars/wells/tree trunks, a wedge for ramps and roofs, a cone for spires/conifers, a sphere for "
        "bushes/domes. A figure is one person as a stand-in: a box or cylinder about 1.7 metres tall, named for the "
        "character, one element per person. Compose a believable, non-overlapping layout with 15 to 60 elements grouped into a few named "
        "groups, with a floor or ground, walls or boundaries, structures, and props. "
        "Scale reference in metres, size elements to match it, do not guess: a person is 1.7 tall, a door is 2.1 high "
        "and 0.9 wide, a table is 0.75 high, a chair seat is 0.45 high, a car is 4.5 long, a stall is 3 wide, "
        "a tree is 4 to 8 tall, one storey is 3 high. "
    )
    if orientation:
        head += (
            f"Fixed orientation, recorded at design time: {orientation}. "
            "Keep every element oriented to it; do not rotate or mirror the layout. "
        )
    if previous:
        return (
            head
            + "Here is the current plan as JSON; return an UPDATED full plan applying this change: "
            + str(prompt)
            + "\nCurrent plan:\n"
            + json.dumps(previous)
        )
    return head + "Scene to block out: " + str(prompt)


def _num(value, default, lo, hi):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n or n in (float("inf"), float("-inf")):
        return default
    return max(lo, min(hi, n))


def _vec3(value, defaults, lo, hi):
    seq = value if isinstance(value, (list, tuple)) else []
    return [_num(seq[i] if i < len(seq) else defaults[i], defaults[i], lo, hi) for i in range(3)]


def _recover_objects(text):
    """Every complete top-level {...} object inside an array text, for when the answer was cut off mid-element."""
    objects, depth, start, in_string, escape = [], 0, None, False, False
    for i, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    objects.append(json.loads(text[start : i + 1]))
                except ValueError:
                    pass
                start = None
    return objects


def _extract_json_array(text, *, recover=True):
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    if not recover:
        root = re.search(r"[\[{]", text)
        if root is None or root.group() != "[":
            return None  # A nested array inside a JSON object is not a plan.
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except ValueError:
            pass
    # the array was truncated (a capped output): recover the complete objects written before the cut
    if recover and start != -1:
        recovered = _recover_objects(text[start:])
        if recovered:
            return recovered
    return None


def parse_plan(text):
    """A sanitised list of blockout elements (at most MAX_ELEMENTS). Empty list when unparseable."""
    data = _extract_json_array(text)
    if not isinstance(data, list):
        return []
    elements = []
    for index, raw in enumerate(data[:MAX_ELEMENTS]):
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or f"Block {index + 1}").strip()[:60] or f"Block {index + 1}"
        category = str(raw.get("category") or DEFAULT_CATEGORY).strip().lower()
        if category not in CATEGORIES:
            category = DEFAULT_CATEGORY
        primitive = str(raw.get("primitive") or "box").strip().lower()
        if primitive not in PRIMITIVES:
            primitive = "box"
        size = _vec3(raw.get("size"), [1.0, 1.0, 1.0], MIN_SIZE, MAX_SIZE)
        position = _vec3(raw.get("position"), [0.0, 0.0, size[2] / 2.0], -MAX_COORD, MAX_COORD)
        rotation = _num(raw.get("rotation"), 0.0, -360.0, 360.0)
        group = str(raw.get("group") or "Blockout").strip()[:60] or "Blockout"
        elements.append(
            {
                "name": name,
                "category": category,
                "primitive": primitive,
                "position": position,
                "size": size,
                "rotation": rotation,
                "group": group,
            }
        )
    return elements


def parse_complete_plan(text):
    """Accept a complete array with optional prose/fences, never a recovered prefix."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        raw = _extract_json_array(text, recover=False)
    if (
        not isinstance(raw, list)
        or not 1 <= len(raw) <= MAX_ELEMENTS
        or any(not isinstance(item, dict) for item in raw)
    ):
        raise ValueError("Expected a complete bounded Blockout array")
    elements = parse_plan(json.dumps(raw, allow_nan=False))
    if len(elements) != len(raw):
        raise ValueError("The Blockout plan is incomplete")
    return elements


def plan_summary(elements):
    """Counts by category and by group, for the tab to show what was designed before or after building."""
    by_category, by_group = {}, {}
    for el in elements:
        by_category[el["category"]] = by_category.get(el["category"], 0) + 1
        by_group[el["group"]] = by_group.get(el["group"], 0) + 1
    return {"total": len(elements), "by_category": by_category, "by_group": by_group}


def geography_note(elements, orientation=""):
    """A plain prose note drafted from a finished plan, for boards and prompts.

    Purely descriptive: counts, groups, footprint, and the tallest
    element, all read off the plan itself. Nothing is invented, and an
    empty plan says so instead of describing a scene that is not there.
    """
    elements = list(elements or [])
    if not elements:
        return "No blockout plan yet."
    summary = plan_summary(elements)
    groups = sorted(summary["by_group"])
    top = sorted(summary["by_category"].items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    top_text = ", ".join(
        f"{CATEGORIES.get(cat, CATEGORIES[DEFAULT_CATEGORY])[0]} {count}" for cat, count in top
    )
    xs, ys, tallest_z, tallest_name = [], [], 0.0, ""
    for el in elements:
        pos = el.get("position") or [0.0, 0.0, 0.0]
        size = el.get("size") or [1.0, 1.0, 1.0]
        xs.append(pos[0] - size[0] / 2.0)
        xs.append(pos[0] + size[0] / 2.0)
        ys.append(pos[1] - size[1] / 2.0)
        ys.append(pos[1] + size[1] / 2.0)
        top_z = pos[2] + size[2] / 2.0
        if top_z > tallest_z:
            tallest_z, tallest_name = top_z, el.get("name") or "Block"
    width = max(xs) - min(xs)
    depth = max(ys) - min(ys)
    note = (
        f"A {width:.1f} by {depth:.1f} metre blockout with {summary['total']} elements "
        f"in {len(groups)} groups ({', '.join(groups)}). "
        f"Largest groups by count: {top_text}. "
        f"Tallest element: {tallest_name} at {tallest_z:.1f} metres."
    )
    if orientation:
        note += f" Fixed orientation: {orientation}."
    return note


def planar_face_uvs(verts, faces):
    """Planar UVs for a mesh, one (u, v) pair per face vertex.

    Pure geometry: no Blender types, so the builder and the unit tests
    share this code. Each face is projected onto the plane of its two
    dominant normal axes and normalized to that face's own extent, so
    a texture maps across every face instead of collapsing to one
    pixel. A face with no extent on an axis maps that axis to 0.5.
    """

    def _normal(face):
        # Newell normal from the face polygon.
        nx = ny = nz = 0.0
        for first, second in zip(face, face[1:] + face[:1], strict=True):
            x0, y0, z0 = verts[first]
            x1, y1, z1 = verts[second]
            nx += (y0 - y1) * (z0 + z1)
            ny += (z0 - z1) * (x0 + x1)
            nz += (x0 - x1) * (y0 + y1)
        return nx, ny, nz

    uvs = []
    for face in faces:
        nx, ny, nz = _normal(face)
        ax, ay, az = abs(nx), abs(ny), abs(nz)
        if ax >= ay and ax >= az:
            axes = (1, 2)
        elif ay >= ax and ay >= az:
            axes = (0, 2)
        else:
            axes = (0, 1)
        coords = [(verts[index][axes[0]], verts[index][axes[1]]) for index in face]
        firsts = [pair[0] for pair in coords]
        seconds = [pair[1] for pair in coords]
        lo_u, hi_u = min(firsts), max(firsts)
        lo_v, hi_v = min(seconds), max(seconds)
        span_u = hi_u - lo_u
        span_v = hi_v - lo_v
        face_uvs = []
        for first, second in coords:
            u = (first - lo_u) / span_u if span_u else 0.5
            v = (second - lo_v) / span_v if span_v else 0.5
            face_uvs.append((u, v))
        uvs.append(face_uvs)
    return uvs
