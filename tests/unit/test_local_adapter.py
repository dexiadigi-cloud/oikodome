# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local provider adapter and the coordinator seam, with a fake LLM.

No sockets: the adapter's LLM client is replaced by a stub whose chat
method records its arguments and returns canned text, so every flow -
quote, prepare, submit, refresh, read back - runs against the real
coordinator and job store exactly as the hosted path does.
"""

from decimal import Decimal

import pytest

from oikodome.core.api.adapter_types import AdapterError
from oikodome.core.api.llm_client import LLMConfig, LLMUnreachable
from oikodome.core.api.local_adapter import ACCOUNT_ID, LLM_MODEL_ID, LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobState, JobStore, StoreConflict

ORIGIN = JobOrigin("file", "scene", "revision", "object")
LOCAL_URL = "http://127.0.0.1:11234/v1"


class FakeLLM:
    """The LLMClient surface LocalAdapter uses: chat and close."""

    def __init__(self, replies=(), error=None):
        self.replies = list(replies)
        self.error = error
        self.calls = []

    def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
        self.calls.append({"system": system, "user": user, "thinking": thinking})
        if self.error is not None:
            raise self.error
        if self.replies:
            return self.replies.pop(0)
        return "fake reply " + str(len(self.calls))

    def close(self):
        pass


def make_adapter(tmp_path, fake=None, *, url=LOCAL_URL, online=lambda: True):
    config = LLMConfig(url, "fake-model")
    return LocalAdapter(
        config, online=online, state_dir=tmp_path / "state", client=fake or FakeLLM()
    )


def make_coordinator(tmp_path, adapter):
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    store = JobStore(tmp_path / "jobs.sqlite3", scope)
    return JobCoordinator(adapter, store), store


def run_flow(coordinator, quote, operation, target_id):
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation=operation,
        target_id=target_id,
        payload=prepared.estimate.payload,
    )
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    return snapshot.record


# -- the seam ---------------------------------------------------------------


def test_coordinator_accepts_the_local_adapter(tmp_path):
    adapter = make_adapter(tmp_path)
    coordinator, store = make_coordinator(tmp_path, adapter)
    assert coordinator.scope == JobScope(LOCAL_URL, ACCOUNT_ID, None, None)
    assert store.scope.account_id == "local-llm"


def test_coordinator_rejects_a_non_adapter(tmp_path):
    scope = JobScope(LOCAL_URL, ACCOUNT_ID, None, None)
    store = JobStore(tmp_path / "jobs.sqlite3", scope)
    with pytest.raises(TypeError):
        JobCoordinator(object(), store)


def test_scope_names_a_local_http_endpoint_but_not_a_public_one():
    assert JobScope(LOCAL_URL, ACCOUNT_ID).service == LOCAL_URL
    with pytest.raises(ValueError):
        JobScope("http://service.example.invalid/v1", ACCOUNT_ID)


# -- identity and the online gate --------------------------------------------


def test_identity_and_network_gate(tmp_path):
    local = make_adapter(tmp_path, online=lambda: False)
    assert local.base_url == LOCAL_URL
    assert local.account_id == "local-llm"
    assert local.project_id is None and local.team_id is None
    # Local endpoints bypass the Online Access predicate entirely (D3).
    assert local.network_allowed() is True

    public = make_adapter(tmp_path, url="https://api.example.invalid/v1", online=lambda: False)
    assert public.network_allowed() is False
    public_on = make_adapter(tmp_path, url="https://api.example.invalid/v1", online=lambda: True)
    assert public_on.network_allowed() is True


def test_model_record_is_the_synthetic_llm(tmp_path):
    adapter = make_adapter(tmp_path)
    record = adapter.model(LLM_MODEL_ID)
    assert record["id"] == LLM_MODEL_ID
    assert record["type"] == "custom"
    names = [field["name"] for field in record["inputs"]]
    assert names == ["instruction", "textInputs", "images", "numOutputs", "model", "thinkingLevel"]
    with pytest.raises(AdapterError):
        adapter.model("model_something-else")


# -- estimates ----------------------------------------------------------------


def test_estimates_are_zero_cost_single_use_and_owned(tmp_path):
    adapter = make_adapter(tmp_path)
    estimate = adapter.estimate_prompt({"mode": "completion", "prompt": "harbor"})
    assert estimate.cost == Decimal(0)
    assert estimate.operation == "prompt"
    assert adapter.owns_estimate(estimate)
    foreign = make_adapter(tmp_path / "other").estimate_prompt(
        {"mode": "completion", "prompt": "harbor"}
    )
    assert not adapter.owns_estimate(foreign)


def test_prompt_estimate_validation_mirrors_the_sdk(tmp_path):
    adapter = make_adapter(tmp_path)
    with pytest.raises(ValueError):
        adapter.estimate_prompt({"mode": "nope", "prompt": "x"})
    with pytest.raises(ValueError):
        adapter.estimate_prompt({"mode": "completion", "prompt": "x", "numResults": 6})
    with pytest.raises(ValueError):
        adapter.estimate_prompt({"mode": "completion", "prompt": "x", "extra": 1})
    with pytest.raises(ValueError):
        adapter.estimate_prompt({"mode": "image-editing", "prompt": "x", "images": ["asset-1"]})
    with pytest.raises(ValueError):
        adapter.estimate_translate({"prompt": "  "})
    with pytest.raises(ValueError):
        adapter.estimate_translate({"prompt": "x", "mode": "completion"})


def test_model_estimate_refuses_images_and_prepares_payload(tmp_path):
    adapter = make_adapter(tmp_path)
    record = adapter.model(LLM_MODEL_ID)
    estimate = adapter.estimate_model(record, {"instruction": "a courtyard"})
    payload = estimate.payload
    assert payload["instruction"] == "a courtyard"
    assert payload["numOutputs"] == 1
    assert payload["model"] == "fake-model"
    assert payload["thinkingLevel"] == "none"
    with pytest.raises(ValueError):
        adapter.estimate_model(record, {"instruction": "x", "images": ["asset-1"]})


# -- end-to-end flows through the real coordinator ------------------------------


def test_prompt_flow_end_to_end(tmp_path):
    fake = FakeLLM(replies=["first", "second"])
    adapter = make_adapter(tmp_path, fake)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_prompt(
        {"mode": "completion", "prompt": "a harbor at dawn", "numResults": 2}, origin=ORIGIN
    )
    assert quote.estimate.cost == Decimal(0)
    record = run_flow(coordinator, quote, "prompt", "prompt")
    assert record.state == JobState.SUCCEEDED
    results = coordinator.read_prompt_results(
        record.intent.request_id, expected_revision=record.revision
    )
    assert results.prompts == ("first", "second")
    assert [call["thinking"] for call in fake.calls] == [False, False]


def test_translate_flow_end_to_end(tmp_path):
    fake = FakeLLM(replies=["hello world"])
    adapter = make_adapter(tmp_path, fake)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_translate({"prompt": "bonjour le monde"}, origin=ORIGIN)
    record = run_flow(coordinator, quote, "translate", "translate")
    assert record.state == JobState.SUCCEEDED
    results = coordinator.read_prompt_results(
        record.intent.request_id, expected_revision=record.revision
    )
    assert results.prompts == ("hello world",)
    assert "bonjour le monde" in fake.calls[0]["user"]


def test_model_flow_end_to_end_and_thinking_opt_in(tmp_path):
    fake = FakeLLM(replies=['{"elements": []}'])
    adapter = make_adapter(tmp_path, fake)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_model(
        LLM_MODEL_ID, {"instruction": "design a courtyard"}, origin=ORIGIN
    )
    record = run_flow(coordinator, quote, "model", LLM_MODEL_ID)
    assert record.state == JobState.SUCCEEDED
    job = adapter.job(record.remote_job_id)
    asset_id = job["metadata"]["assetIds"][0]
    result = coordinator.read_model_text(
        record.intent.request_id, expected_revision=record.revision, asset_id=asset_id
    )
    assert result.text == '{"elements": []}'
    assert fake.calls[0]["thinking"] is False

    thinking_fake = FakeLLM(replies=["plan"])
    thinking_adapter = make_adapter(tmp_path / "thinking", thinking_fake)
    thinking_coordinator, _ = make_coordinator(tmp_path / "thinking", thinking_adapter)
    quote = thinking_coordinator.quote_model(
        LLM_MODEL_ID, {"instruction": "design", "thinkingLevel": "high"}, origin=ORIGIN
    )
    run_flow(thinking_coordinator, quote, "model", LLM_MODEL_ID)
    assert thinking_fake.calls[0]["thinking"] is True


def test_failed_llm_call_becomes_a_failed_job_not_an_uncertain_one(tmp_path):
    fake = FakeLLM(error=LLMUnreachable())
    adapter = make_adapter(tmp_path, fake)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_prompt({"mode": "completion", "prompt": "x"}, origin=ORIGIN)
    record = run_flow(coordinator, quote, "prompt", "prompt")
    assert record.state == JobState.FAILED
    # A failed job has no readable results: the results layer refuses it
    # as not-succeeded, the same as a hosted failure.
    with pytest.raises(StoreConflict):
        coordinator.read_prompt_results(record.intent.request_id, expected_revision=record.revision)


def test_estimate_cannot_be_submitted_twice(tmp_path):
    adapter = make_adapter(tmp_path)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_prompt({"mode": "completion", "prompt": "x"}, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="prompt",
        target_id="prompt",
        payload=prepared.estimate.payload,
    )
    with pytest.raises(ValueError):
        adapter.submit_estimate(prepared.estimate, before_send=lambda: None)


def test_public_endpoint_submit_respects_the_online_gate(tmp_path):
    adapter = make_adapter(tmp_path, url="https://api.example.invalid/v1", online=lambda: False)
    estimate = adapter.estimate_prompt({"mode": "completion", "prompt": "x"})
    claimed = []
    with pytest.raises(AdapterError):
        adapter.submit_estimate(estimate, before_send=lambda: claimed.append(True))
    assert claimed == []
    # The gate fires before the claim, so the estimate is still usable.
    assert adapter.owns_estimate(estimate)


# -- persistence -----------------------------------------------------------------


def test_jobs_and_assets_survive_a_fresh_adapter(tmp_path):
    fake = FakeLLM(replies=["plan text"])
    adapter = make_adapter(tmp_path, fake)
    coordinator, _store = make_coordinator(tmp_path, adapter)
    quote = coordinator.quote_model(LLM_MODEL_ID, {"instruction": "design"}, origin=ORIGIN)
    record = run_flow(coordinator, quote, "model", LLM_MODEL_ID)
    job_id = record.remote_job_id
    asset_id = adapter.job(job_id)["metadata"]["assetIds"][0]

    fresh = make_adapter(tmp_path, FakeLLM())
    assert fresh.job(job_id)["status"] == "success"
    asset = fresh.asset(asset_id)
    assert asset["kind"] == "text"
    assert asset["properties"]["preview"] == "plan text"
    assert [job["jobId"] for job in fresh.recent_jobs()] == [job_id]
    with pytest.raises(AdapterError):
        fresh.job("local-does-not-exist")
    with pytest.raises(AdapterError):
        fresh.asset("local-asset-does-not-exist")


def test_hosted_only_lanes_raise_adapter_error(tmp_path):
    adapter = make_adapter(tmp_path)
    for call in (
        lambda: adapter.workflow("workflow-1"),
        lambda: adapter.estimate_workflow({"id": "w"}, {}),
        lambda: adapter.teams(),
        lambda: adapter.create_collection("x"),
        lambda: adapter.create_upload(),
        lambda: adapter.jobs(),
    ):
        with pytest.raises(AdapterError):
            call()
