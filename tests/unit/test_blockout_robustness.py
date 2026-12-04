# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blockout robustness: the messy reality around the happy path.

Real local models fence their JSON, pad it with prose, truncate it,
invent categories, omit fields and produce runaway numbers. These
tests pin what the scene module and the local flow do with each of
those, at the counts and shapes a user will actually hit.
"""

import json

import pytest

from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LLM_MODEL_ID, LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobStore
from oikodome.core.scene import blockout
from tests.unit.test_blockout_local import FakeLLM, make_plan

ORIGIN = JobOrigin("file", "scene", "revision", "object")


# -- the instruction matrix -----------------------------------------------------


@pytest.mark.parametrize("scene_type", [row[0] for row in blockout.SCENE_TYPES])
@pytest.mark.parametrize("scale", [row[0] for row in blockout.SCALES])
def test_instruction_matrix(scene_type, scale):
    text = blockout.instruction("a place", scene_type, scale)
    assert "Output ONLY a JSON array" in text
    assert "15 to 60 elements" in text
    assert "a place" in text


def test_instruction_for_an_unknown_scene_type_still_works():
    text = blockout.instruction("a place", "underwater", "human")
    assert "Kind: scene" in text


# -- element-count edges, through the parser -------------------------------------


@pytest.mark.parametrize("count", [1, 15, 60, blockout.MAX_ELEMENTS])
def test_accepted_counts(count):
    elements = blockout.parse_complete_plan(json.dumps(make_plan(count)))
    assert len(elements) == count


def test_zero_and_over_max_counts_are_rejected():
    with pytest.raises(ValueError):
        blockout.parse_complete_plan("[]")
    with pytest.raises(ValueError):
        blockout.parse_complete_plan(json.dumps(make_plan(blockout.MAX_ELEMENTS + 1)))


# -- messy model output ------------------------------------------------------------


def test_fenced_and_prose_padded_output_is_accepted():
    plan = json.dumps(make_plan(15))
    assert len(blockout.parse_complete_plan(f"```json\n{plan}\n```")) == 15
    assert len(blockout.parse_complete_plan(f"Here is the plan:\n{plan}\nDone.")) == 15


@pytest.mark.parametrize(
    "text",
    [
        '{"elements": []}',  # an object wrapper is not a plan
        "[1, 2, 3]",  # entries must be objects
        '[{"name": "x",}]',  # trailing comma: invalid JSON, not repaired
        '[{"name": "x", "position": [NaN, 0, 0]}]',  # NaN is not a plan value
        "",  # nothing at all
    ],
)
def test_unusable_output_is_rejected(text):
    with pytest.raises(ValueError):
        blockout.parse_complete_plan(text)


def test_missing_fields_get_defaults_and_unknown_values_are_coerced():
    raw = [{"category": "hologram", "primitive": "torus", "name": "x" * 500}]
    (element,) = blockout.parse_complete_plan(json.dumps(raw))
    assert element["category"] == "other"
    assert element["primitive"] == "box"
    assert element["size"] == [1.0, 1.0, 1.0]
    assert element["position"] == [0.0, 0.0, 0.5]
    assert element["group"] == "Blockout"
    assert len(element["name"]) == 60


def test_rotation_and_numbers_are_clamped():
    raw = [{"rotation": 720, "size": [0.001, 1, 1], "position": [99999, 0, 1]}]
    (element,) = blockout.parse_complete_plan(json.dumps(raw))
    assert element["rotation"] == 360.0
    assert element["size"][0] == blockout.MIN_SIZE
    assert element["position"][0] == blockout.MAX_COORD


# -- flow-level behaviour -----------------------------------------------------------


def make_coordinator(tmp_path, llm):
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(config, online=lambda: True, state_dir=tmp_path / "state", client=llm)
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    return JobCoordinator(adapter, JobStore(tmp_path / "jobs.sqlite3", scope)), adapter


def run_model(coordinator, parameters):
    quote = coordinator.quote_model(LLM_MODEL_ID, parameters, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="model",
        target_id=LLM_MODEL_ID,
        payload=prepared.estimate.payload,
    )
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    return record.intent.request_id, snapshot.record.revision


def read_plan(coordinator, request_id, revision):
    listed = coordinator.load_results(request_id, expected_revision=revision)
    return coordinator.read_model_text(
        request_id,
        expected_revision=listed.revision,
        asset_id=listed.results[0].asset.asset_id,
    ).text


def test_refine_chain_design_refine_refine(tmp_path):
    first = make_plan(15)
    second = make_plan(16, shift=1.0)
    third = make_plan(17, shift=2.0)
    llm = FakeLLM([json.dumps(first), json.dumps(second), json.dumps(third)])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    text1 = read_plan(
        coordinator,
        *run_model(
            coordinator, {"instruction": blockout.instruction("a courtyard", "exterior", "human")}
        ),
    )
    plan1 = blockout.parse_complete_plan(text1)
    instruction2 = blockout.instruction("shift it", "exterior", "human", previous=plan1)
    text2 = read_plan(coordinator, *run_model(coordinator, {"instruction": instruction2}))
    plan2 = blockout.parse_complete_plan(text2)
    instruction3 = blockout.instruction("shift it again", "exterior", "human", previous=plan2)
    text3 = read_plan(coordinator, *run_model(coordinator, {"instruction": instruction3}))
    plan3 = blockout.parse_complete_plan(text3)
    assert (len(plan1), len(plan2), len(plan3)) == (15, 16, 17)
    # Each refine instruction carried the plan produced by the step before.
    assert json.dumps(plan1) in llm.calls[1]["user"]
    assert json.dumps(plan2) in llm.calls[2]["user"]


def test_deep_reasoning_toggle_reaches_the_model(tmp_path):
    llm = FakeLLM([json.dumps(make_plan(15))])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    run_model(
        coordinator,
        {
            "instruction": blockout.instruction("a hard layout", "level", "district"),
            "thinkingLevel": "low",
        },
    )
    assert llm.calls[0]["thinking"] is True


def test_blockout_job_survives_a_restart(tmp_path):
    llm = FakeLLM([json.dumps(make_plan(15))])
    coordinator, adapter = make_coordinator(tmp_path, llm)
    request_id, revision = run_model(
        coordinator, {"instruction": blockout.instruction("a courtyard", "exterior", "human")}
    )
    text_before = read_plan(coordinator, request_id, revision)
    adapter.close()
    # A fresh adapter, store and coordinator over the same directories
    # (a Blender restart) still list and read the finished job.
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter2 = LocalAdapter(
        config, online=lambda: True, state_dir=tmp_path / "state", client=FakeLLM([])
    )
    scope = JobScope(adapter2.base_url, adapter2.account_id, None, None)
    store2 = JobStore(tmp_path / "jobs.sqlite3", scope)
    coordinator2 = JobCoordinator(adapter2, store2)
    record = store2.get(request_id)
    text_after = read_plan(coordinator2, request_id, record.revision)
    assert text_after == text_before
    assert len(blockout.parse_complete_plan(text_after)) == 15
    adapter2.close()
