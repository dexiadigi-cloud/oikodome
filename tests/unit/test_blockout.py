# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from oikodome.core.scene import blockout


def test_parses_rich_elements():
    text = '[{"name": "Well", "category": "water", "primitive": "cylinder", "position": [0,0,0.5], "size": [1.6,1.6,1], "rotation": 45, "group": "Center"}]'
    els = blockout.parse_plan(text)
    assert len(els) == 1
    el = els[0]
    assert el["name"] == "Well" and el["category"] == "water" and el["primitive"] == "cylinder"
    assert el["rotation"] == 45.0 and el["group"] == "Center"
    assert el["size"] == [1.6, 1.6, 1.0]


def test_tolerates_fence_prose_and_fills_defaults():
    text = 'Here you go:\n```json\n[{"name": "Wall", "size": [4, 0.3, 3]}]\n```'
    el = blockout.parse_plan(text)[0]
    assert el["primitive"] == "box"  # default primitive
    assert el["category"] == "other"  # default category
    assert el["group"] == "Blockout"  # default group
    assert el["position"] == [0.0, 0.0, 1.5]  # sits on the ground (z = size_z / 2)
    assert el["rotation"] == 0.0


@pytest.mark.parametrize(
    "wrapper",
    [
        "{}",
        "```json\n{}\n```",
        "```\n{}\n```",
        "Here is the plan:\n{}\nDone.",
        "Here is the plan:\n```json\n{}\n```\nDone.",
    ],
)
def test_complete_plan_accepts_wrappers_and_preserves_every_element(wrapper):
    plan = json.dumps([{"name": "Wall", "size": [4, 0.3, 3]}, {"name": "Tower"}])
    assert blockout.parse_complete_plan(wrapper.format(plan)) == blockout.parse_plan(plan)


@pytest.mark.parametrize(
    "text",
    [
        '[{"name":"Complete prefix"},',
        '```json\n[{"name":"Complete prefix"}, {"size":[1,2,3]}\n```',
        'Here is the plan:\n[{"name":"Complete prefix"}, {"size":[1,2,3]}',
        '```json\n[{"name":"Bad"},]\n```',
        "{}",
        '{"plan":[{}]}',
        '```json\n{"plan":[{}]}\n```',
        'Here is the plan:\n{"plan":[{}]}',
        "[]",
        "[{},2]",
        '[{"size":[NaN,1,2]}]',
        json.dumps([{}] * (blockout.MAX_ELEMENTS + 1)),
    ],
)
def test_complete_plan_never_recovers_a_prefix_or_silently_drops_elements(text):
    with pytest.raises(ValueError):
        blockout.parse_complete_plan(text)


def test_bad_enums_fall_back_and_values_clamp():
    text = '[{"name": "", "category": "spaceship", "primitive": "torus", "size": [99999, -5, "x"], "rotation": 9999, "position": [1e9,0,0]}]'
    el = blockout.parse_plan(text)[0]
    assert el["name"] == "Block 1"
    assert el["category"] == "other" and el["primitive"] == "box"
    assert el["size"] == [blockout.MAX_SIZE, blockout.MIN_SIZE, 1.0]
    assert el["rotation"] == 360.0
    assert el["position"][0] == blockout.MAX_COORD


def test_recovers_elements_from_a_truncated_array():
    # a capped LLM answer cut off mid-element: keep the complete objects, drop the incomplete tail
    truncated = (
        '[{"name": "Floor", "category": "floor", "primitive": "box", "size": [10,10,0.2]}, '
        '{"name": "Wall", "category": "wall", "size": [10,0.2,5]}, '
        '{"name": "Desk", "category": "furniture", "position": [0.0, 3'
    )
    els = blockout.parse_plan(truncated)
    assert [e["name"] for e in els] == ["Floor", "Wall"]


def test_unparseable_returns_empty_and_count_is_capped():
    assert blockout.parse_plan("nope") == []
    assert blockout.parse_plan("") == []
    many = "[" + ",".join('{"name":"b"}' for _ in range(400)) + "]"
    assert len(blockout.parse_plan(many)) == blockout.MAX_ELEMENTS


def test_plan_summary_counts_by_category_and_group():
    els = blockout.parse_plan(
        '[{"name":"a","category":"wall","group":"G1"},{"name":"b","category":"wall","group":"G2"},{"name":"c","category":"prop","group":"G1"}]'
    )
    summary = blockout.plan_summary(els)
    assert summary["total"] == 3
    assert summary["by_category"] == {"wall": 2, "prop": 1}
    assert summary["by_group"] == {"G1": 2, "G2": 1}


def test_instruction_includes_scene_type_and_refine():
    base = blockout.instruction("a square", scene_type="exterior", scale="human")
    assert "market" not in base and "JSON array" in base and "a square" in base
    refine = blockout.instruction("add a tower", previous=[{"name": "x"}])
    assert "UPDATED" in refine and "add a tower" in refine


def test_refinement_instruction_preserves_complete_plan_without_design_framing():
    previous = [{"name": "Long named layout element " + str(index)} for index in range(200)]
    instruction = blockout.instruction("add one door", previous=previous)
    assert "Scene to block out:" not in instruction
    assert "UPDATED full plan applying this change: add one door" in instruction
    assert json.loads(instruction.split("\nCurrent plan:\n")[1]) == previous


def test_figure_category_survives_parse_and_has_a_stable_colour():
    els = blockout.parse_plan(
        '[{"name":"Child 1","category":"figure"},{"name":"Child 1","category":"figure"},'
        '{"name":"Woman at well","category":"figure"}]'
    )
    assert [el["category"] for el in els] == ["figure", "figure", "figure"]
    assert blockout.figure_color("Child 1") == blockout.figure_color("child 1")
    assert blockout.figure_color("Child 1") in blockout.FIGURE_COLORS
    assert blockout.figure_color("Woman at well") in blockout.FIGURE_COLORS


def test_instruction_carries_the_scale_sheet_and_figure():
    text = blockout.instruction("a courtyard")
    assert "figure" in text
    assert "a person is 1.7 tall" in text
    assert "a door is 2.1 high" in text
    assert "one storey is 3 high" in text


def test_instruction_orientation_is_included_only_when_set():
    assert "Fixed orientation" not in blockout.instruction("a courtyard")
    oriented = blockout.instruction("a courtyard", orientation="north wall at +Y, gate faces south")
    assert "north wall at +Y, gate faces south" in oriented
    refined = blockout.instruction(
        "add a bench", previous=[{"name": "x"}], orientation="north wall at +Y"
    )
    assert "north wall at +Y" in refined
    assert "UPDATED" in refined


def test_geography_note_describes_counts_footprint_and_tallest():
    els = blockout.parse_plan(
        '[{"name":"Tower","category":"structure","group":"G1","position":[0,0,4.5],"size":[2,2,9]},'
        '{"name":"Oak","category":"vegetation","group":"G2","position":[10,0,2],"size":[2,2,4]},'
        '{"name":"Bench","category":"furniture","group":"G2","position":[-5,5,0.5],"size":[2,1,1]}]'
    )
    note = blockout.geography_note(els, orientation="north wall at +Y")

    assert "3 elements" in note
    assert "G1" in note and "G2" in note
    assert "Tallest element: Tower at 9.0 metres" in note
    assert "Fixed orientation: north wall at +Y." in note


def test_geography_note_says_so_for_an_empty_plan():
    assert blockout.geography_note([]) == "No blockout plan yet."


def test_planar_face_uvs_maps_a_box_top_to_the_unit_square():
    verts = [
        (-0.5, -0.5, -0.5),
        (0.5, -0.5, -0.5),
        (0.5, 0.5, -0.5),
        (-0.5, 0.5, -0.5),
        (-0.5, -0.5, 0.5),
        (0.5, -0.5, 0.5),
        (0.5, 0.5, 0.5),
        (-0.5, 0.5, 0.5),
    ]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]

    uvs = blockout.planar_face_uvs(verts, faces)

    assert uvs[1] == [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for face_uvs in uvs:
        for u, v in face_uvs:
            assert 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0


def test_planar_face_uvs_projects_a_side_face_on_its_own_axes():
    verts = [(0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (0.5, 0.5, 0.5), (0.5, -0.5, 0.5)]

    assert blockout.planar_face_uvs(verts, [(0, 1, 2, 3)]) == [
        [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    ]


def test_planar_face_uvs_degenerate_face_maps_to_the_center():
    assert blockout.planar_face_uvs([(1.0, 2.0, 3.0)], [(0, 0, 0)]) == [
        [(0.5, 0.5), (0.5, 0.5), (0.5, 0.5)]
    ]
