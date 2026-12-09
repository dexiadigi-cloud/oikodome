# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blockout on the local provider, end to end without Blender.

Drives the exact sequence blender/blockout_jobs.py drives: build the
instruction with the real scene module, quote the synthetic LLM model,
submit, refresh, list results through the coordinator manifest, read
the plan text, and parse it with the real plan parser. Design produces
a plan the parser accepts, Refine carries the current plan inside its
instruction and returns an updated one, and malformed model output
fails at the parser - the point where the Blender layer would surface
its error - with no plan produced.
"""

import json

import pytest

from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LLM_MODEL_ID, LocalAdapter
from oikodome.core.jobs.coordinator import DuplicateRequestError, JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobState, JobStore
from oikodome.core.scene import blockout

ORIGIN = JobOrigin("file", "scene", "revision", "object")


def make_plan(count, *, group="Courtyard", shift=0.0):
    """A valid plan: ground, walls, structures and props, `count` elements."""
    elements = [
        {
            "name": "Ground",
            "category": "floor",
            "primitive": "plane",
            "position": [0, 0, 0],
            "size": [20, 20, 0.1],
            "rotation": 0,
            "group": group,
        }
    ]
    for index in range(count - 1):
        elements.append(
            {
                "name": f"Element {index + 1}",
                "category": "structure" if index % 3 else "prop",
                "primitive": "box",
                "position": [index * 1.5 + shift, index % 4, 1],
                "size": [1, 1, 2],
                "rotation": 0,
                "group": group,
            }
        )
    return elements


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
        self.calls.append({"system": system, "user": user, "thinking": thinking})
        return self.replies.pop(0)

    def close(self):
        pass


def make_coordinator(tmp_path, llm):
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(config, online=lambda: True, state_dir=tmp_path / "state", client=llm)
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    return JobCoordinator(adapter, JobStore(tmp_path / "jobs.sqlite3", scope)), adapter


def run_blockout(coordinator, instruction):
    """The blockout_jobs sequence, minus bpy: quote, submit, refresh, list, read."""
    quote = coordinator.quote_model(LLM_MODEL_ID, {"instruction": instruction}, origin=ORIGIN)
    assert quote.estimate.cost == 0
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
    assert snapshot.record.state == JobState.SUCCEEDED
    listed = coordinator.load_results(
        record.intent.request_id, expected_revision=snapshot.record.revision
    )
    assert len(listed.results) == 1
    asset = listed.results[0].asset
    assert asset.media_type == "text/plain"
    result = coordinator.read_model_text(
        record.intent.request_id, expected_revision=listed.revision, asset_id=asset.asset_id
    )
    return result.text


def test_design_produces_a_plan_the_parser_accepts(tmp_path):
    plan = make_plan(20)
    llm = FakeLLM([json.dumps(plan)])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    instruction = blockout.instruction("a walled courtyard with a well", "exterior", "human")
    text = run_blockout(coordinator, instruction)
    elements = blockout.parse_complete_plan(text)
    assert len(elements) == 20
    assert elements[0]["category"] == "floor"
    summary = blockout.plan_summary(elements)
    assert summary["total"] == 20
    assert summary["by_group"] == {"Courtyard": 20}
    # The instruction that reached the model is the scene module's own.
    assert "Output ONLY a JSON array" in llm.calls[0]["user"]
    assert "a walled courtyard with a well" in llm.calls[0]["user"]
    assert llm.calls[0]["thinking"] is False


def test_refine_carries_the_current_plan_and_updates_it(tmp_path):
    original = make_plan(15)
    refined = make_plan(16, shift=2.0)
    llm = FakeLLM([json.dumps(refined)])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    instruction = blockout.instruction(
        "move everything two metres east and add one element",
        "exterior",
        "human",
        previous=original,
    )
    text = run_blockout(coordinator, instruction)
    elements = blockout.parse_complete_plan(text)
    assert len(elements) == 16
    assert elements[1]["position"][0] == pytest.approx(2.0)
    # The current plan travelled inside the refine instruction.
    assert "Current plan:" in llm.calls[0]["user"]
    assert json.dumps(original) in llm.calls[0]["user"]


def test_parser_clamps_runaway_values_from_the_model(tmp_path):
    plan = make_plan(15)
    plan[1]["size"] = [99999, 1, 1]
    plan[1]["position"] = [99999, 0, 1]
    llm = FakeLLM([json.dumps(plan)])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    text = run_blockout(coordinator, blockout.instruction("a courtyard", "exterior", "human"))
    elements = blockout.parse_complete_plan(text)
    assert elements[1]["size"][0] == blockout.MAX_SIZE
    assert elements[1]["position"][0] == blockout.MAX_COORD


def test_malformed_model_output_fails_at_the_parser(tmp_path):
    llm = FakeLLM(["I cannot do that, here is some prose instead."])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    text = run_blockout(coordinator, blockout.instruction("a courtyard", "exterior", "human"))
    # The job itself succeeded - the model answered - but no plan can be
    # read from the answer, which is exactly where blockout_jobs stops
    # and reports its error instead of touching the scene.
    with pytest.raises(ValueError):
        blockout.parse_complete_plan(text)


def test_truncated_plan_is_rejected_not_partially_applied(tmp_path):
    plan = make_plan(20)
    truncated = json.dumps(plan)[: len(json.dumps(plan)) // 2]
    llm = FakeLLM([truncated])
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    text = run_blockout(coordinator, blockout.instruction("a courtyard", "exterior", "human"))
    with pytest.raises(ValueError):
        blockout.parse_complete_plan(text)


def test_failed_refresh_keeps_the_provider_cause(tmp_path):
    from oikodome.core.api.llm_client import LLMError

    class FailingLLM:
        def chat(self, *args, **kwargs):
            raise LLMError("endpoint refused the model")

        def close(self):
            pass

    coordinator, _adapter = make_coordinator(tmp_path, FailingLLM())
    quote = coordinator.quote_model(LLM_MODEL_ID, {"instruction": "a courtyard"}, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="model",
        target_id=LLM_MODEL_ID,
        payload=prepared.estimate.payload,
    )
    assert record.state == JobState.REMOTE
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    assert snapshot.record.state == JobState.FAILED
    assert snapshot.record.error == "endpoint refused the model"


def _two_identical_prepared(tmp_path):
    plan = make_plan(20)
    llm = FakeLLM([json.dumps(plan)])
    coordinator, adapter = make_coordinator(tmp_path, llm)
    instruction = blockout.instruction("a walled courtyard with a well", "exterior", "human")
    first = coordinator.prepare_quote(
        coordinator.quote_model(LLM_MODEL_ID, {"instruction": instruction}, origin=ORIGIN)
    )
    second = coordinator.prepare_quote(
        coordinator.quote_model(LLM_MODEL_ID, {"instruction": instruction}, origin=ORIGIN)
    )
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    store = JobStore(tmp_path / "jobs.sqlite3", scope)
    in_flight = store.transition(
        first.intent.request_id,
        expected_revision=0,
        state=JobState.SUBMITTING,
    )
    return coordinator, first, second, in_flight


def test_identical_second_submission_is_refused_while_first_is_sending(tmp_path):
    coordinator, _first, second, _in_flight = _two_identical_prepared(tmp_path)
    with pytest.raises(DuplicateRequestError):
        coordinator.submit(
            second,
            origin=ORIGIN,
            operation="model",
            target_id=LLM_MODEL_ID,
            payload=second.estimate.payload,
        )


def test_reviewed_twin_lets_the_second_submission_through(tmp_path):
    coordinator, first, second, in_flight = _two_identical_prepared(tmp_path)
    coordinator.mark_unconfirmed_reviewed(
        first.intent.request_id, expected_revision=in_flight.revision
    )
    record = coordinator.submit(
        second,
        origin=ORIGIN,
        operation="model",
        target_id=LLM_MODEL_ID,
        payload=second.estimate.payload,
    )
    assert record.state == JobState.REMOTE
    assert record.intent.request_id == second.intent.request_id
