# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Coordinator-side completion persistence: terminal state and results
reach the store through one command, with no presentation driver polling.

The local adapter finishes a job inside submit, yet the record lands at
REMOTE like a hosted job. persist_completion is the command an MCP tool
(or any headless caller) uses to persist the outcome: refresh once, and
for a model job load the result manifest. Prompt jobs carry their output
in job metadata and must not be sent through manifest loading.
"""

import pytest

from oikodome.core.jobs.coordinator import StoreConflict
from oikodome.core.jobs.store import JobState
from tests.unit.test_local_adapter import ORIGIN, FakeLLM, make_adapter, make_coordinator

MODEL = "model_oikodome-llm"


def submit_model(tmp_path, fake=None):
    adapter = make_adapter(tmp_path, fake)
    coordinator, store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_model(
        MODEL, {"instruction": "a courtyard", "numOutputs": 1}, origin=ORIGIN
    )
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation=prepared.estimate.operation,
        target_id=prepared.estimate.target_id,
        payload=prepared.estimate.payload,
    )
    return coordinator, store, record


def submit_prompt(tmp_path):
    adapter = make_adapter(tmp_path)
    coordinator, store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_prompt({"mode": "completion", "prompt": "x"}, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation=prepared.estimate.operation,
        target_id=prepared.estimate.target_id,
        payload=prepared.estimate.payload,
    )
    return coordinator, store, record


def test_submit_lands_remote_before_persistence(tmp_path):
    _, store, record = submit_model(tmp_path)
    assert record.state == JobState.REMOTE
    assert store.get(record.intent.request_id).results == ()


def test_persist_completion_loads_model_manifest(tmp_path):
    coordinator, _, record = submit_model(tmp_path, FakeLLM(replies=["plan text"]))
    done = coordinator.persist_completion(
        record.intent.request_id, expected_revision=record.revision
    )
    assert done.state == JobState.SUCCEEDED
    assert len(done.results) == 1
    assert done.results[0].asset.media_type == "text/plain"
    # A second call is a no-op read of the same finished record.
    again = coordinator.persist_completion(done.intent.request_id, expected_revision=done.revision)
    assert again == done


def test_persist_completion_skips_manifest_for_prompt_jobs(tmp_path):
    coordinator, _, record = submit_prompt(tmp_path)
    done = coordinator.persist_completion(
        record.intent.request_id, expected_revision=record.revision
    )
    assert done.state == JobState.SUCCEEDED
    assert done.results == ()
    prompts = coordinator.read_prompt_results(
        done.intent.request_id, expected_revision=done.revision
    )
    assert prompts.prompts


def test_persist_completion_refuses_unconfirmed_states(tmp_path):
    adapter = make_adapter(tmp_path)
    coordinator, store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_prompt({"mode": "completion", "prompt": "x"}, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = store.get(prepared.intent.request_id)
    assert record.state == JobState.PREPARED
    with pytest.raises(StoreConflict):
        coordinator.persist_completion(record.intent.request_id, expected_revision=record.revision)


def test_persist_completion_checks_revision(tmp_path):
    coordinator, _, record = submit_model(tmp_path)
    with pytest.raises(StoreConflict):
        coordinator.persist_completion(
            record.intent.request_id, expected_revision=record.revision + 1
        )
