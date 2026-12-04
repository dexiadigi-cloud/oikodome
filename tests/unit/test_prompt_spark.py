# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prompt Spark templates and their wiring through the local adapter.

The templates are pure functions, tested directly. The adapter tests use
a recording fake LLM to prove each mode reaches the endpoint in its
templated form, that repeated results vary on purpose, and that
image-carrying requests are refused before any call is made.
"""

import pytest

from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobStore
from oikodome.core.scene.prompt_spark import MODES, spark_messages, translate_messages

ORIGIN = JobOrigin("file", "scene", "revision", "object")


# -- the templates themselves -------------------------------------------------


@pytest.mark.parametrize("mode", sorted(MODES))
def test_every_mode_shapes_a_brief(mode):
    system, user, temperature = spark_messages(mode, "a lighthouse in a storm")
    assert "a lighthouse in a storm" in user
    if mode == "camera-language":
        assert "only the finished camera language" in system
        assert temperature == 0.3
    else:
        assert "only the finished prompt text" in system
        assert temperature == 0.7
    assert "{prompt}" not in user and "{model}" not in user


@pytest.mark.parametrize("mode", sorted(MODES))
def test_every_mode_handles_an_empty_brief(mode):
    _system, user, _temperature = spark_messages(mode, "")
    assert user.strip()
    assert "{prompt}" not in user and "{model}" not in user


def test_mode_intents_are_distinct():
    brief = "a red barn"
    users = {mode: spark_messages(mode, brief)[1] for mode in MODES}
    assert "Rewrite the following generation prompt" in users["completion"]
    assert "Write a complete generation prompt from this brief" in users["structured"]
    assert "Expand this short idea" in users["inventive"]
    assert "image-edit instruction" in users["image-editing"]
    assert "camera language for this shot sequence" in users["camera-language"]
    assert users["contextual"] != users["completion"]


def test_camera_language_names_every_block_field_and_the_disclaimer():
    _system, user, _t = spark_messages(
        "camera-language", "Shot 1, frames 1-48, facing north, 35mm, eye height, push in"
    )
    for field in ("shot number and frames", "facing", "lens", "height", "move"):
        assert field in user
    assert "do not invent shots" in user
    assert "Stand-ins and grey shapes are blocking placeholders" in user
    assert "single-still form" in user


def test_camera_language_stays_faithful_at_any_result_index():
    for index in (0, 1, 2):
        _system, user, temperature = spark_messages("camera-language", "Shot 1", index=index)
        assert temperature == 0.3
        assert "different angle" not in user


def test_camera_language_empty_brief_invents_a_sequence():
    _system, user, _t = spark_messages("camera-language", "")
    assert "three-shot sequence" in user
    assert "Stand-ins and grey shapes are blocking placeholders" in user


def test_camera_language_nudges_full_shot_coverage():
    _system, user, _t = spark_messages(
        "camera-language", "Shot 1, frames 1-48. Shot 2, frames 49-96."
    )
    assert "Cover every shot in the brief, in order, and do not stop after the first shot." in user
    _system, empty_user, _t = spark_messages("camera-language", "")
    assert "all three shots, in order" in empty_user


def test_contextual_modes_name_the_target_model():
    _system, user, _t = spark_messages("contextual-v2", "a barn", model_id="model_image-pro")
    assert "model_image-pro" in user
    _system, user, _t = spark_messages("contextual-v2", "a barn")
    assert "the target generation model" in user


def test_variation_ladder_and_angles():
    temperatures = [spark_messages("completion", "x", index=i)[2] for i in range(6)]
    assert temperatures == [0.7, 0.9, 1.0, 1.1, 1.2, 1.2]
    first = spark_messages("completion", "x", index=0)[1]
    assert "different angle" not in first
    for index in range(1, 5):
        assert "different angle" in spark_messages("completion", "x", index=index)[1]


def test_template_input_validation():
    with pytest.raises(ValueError):
        spark_messages("nope", "x")
    with pytest.raises(ValueError):
        spark_messages("completion", None)
    with pytest.raises(ValueError):
        spark_messages("completion", "x", index=-1)
    with pytest.raises(ValueError):
        translate_messages("   ")


def test_translate_template():
    system, user, temperature = translate_messages("bonjour le monde")
    assert user == "bonjour le monde"
    assert "only the English translation" in system
    assert temperature == 0.3


# -- through the adapter ---------------------------------------------------------


class RecordingLLM:
    def __init__(self):
        self.calls = []

    def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
        self.calls.append(
            {"system": system, "user": user, "thinking": thinking, "temperature": temperature}
        )
        return "sparked " + str(len(self.calls))

    def close(self):
        pass


def make_coordinator(tmp_path, llm):
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(config, online=lambda: True, state_dir=tmp_path / "state", client=llm)
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    return JobCoordinator(adapter, JobStore(tmp_path / "jobs.sqlite3", scope)), adapter


def run_prompt(tmp_path, llm, parameters):
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    quote = coordinator.quote_prompt(parameters, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="prompt",
        target_id="prompt",
        payload=prepared.estimate.payload,
    )
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    results = coordinator.read_prompt_results(
        record.intent.request_id, expected_revision=snapshot.record.revision
    )
    return results.prompts


def test_rewrite_flow_sends_the_completion_template(tmp_path):
    llm = RecordingLLM()
    prompts = run_prompt(tmp_path, llm, {"mode": "completion", "prompt": "a lighthouse in a storm"})
    assert prompts == ("sparked 1",)
    call = llm.calls[0]
    assert "Rewrite the following generation prompt" in call["user"]
    assert "a lighthouse in a storm" in call["user"]
    assert call["thinking"] is False
    assert call["temperature"] == 0.7


def test_new_prompt_flow_sends_the_structured_template(tmp_path):
    llm = RecordingLLM()
    run_prompt(tmp_path, llm, {"mode": "structured", "prompt": "a red barn at dusk"})
    assert "Write a complete generation prompt from this brief" in llm.calls[0]["user"]


def test_model_aware_flow_names_the_model(tmp_path):
    llm = RecordingLLM()
    run_prompt(
        tmp_path,
        llm,
        {"mode": "contextual-v2", "prompt": "a barn", "modelId": "model_image-pro"},
    )
    assert "model_image-pro" in llm.calls[0]["user"]


def test_multiple_results_vary_on_purpose(tmp_path):
    llm = RecordingLLM()
    prompts = run_prompt(tmp_path, llm, {"mode": "completion", "prompt": "a barn", "numResults": 3})
    assert prompts == ("sparked 1", "sparked 2", "sparked 3")
    assert [call["temperature"] for call in llm.calls] == [0.7, 0.9, 1.0]
    assert "different angle" not in llm.calls[0]["user"]
    assert "different angle" in llm.calls[1]["user"]
    assert "different angle" in llm.calls[2]["user"]


def test_camera_flow_sends_the_camera_template_cool(tmp_path):
    llm = RecordingLLM()
    run_prompt(
        tmp_path,
        llm,
        {"mode": "camera-language", "prompt": "Shot 1, frames 1-48, facing north"},
    )
    assert "Shot data: Shot 1, frames 1-48, facing north" in llm.calls[0]["user"]
    assert "Stand-ins and grey shapes are blocking placeholders" in llm.calls[0]["user"]
    assert llm.calls[0]["temperature"] == 0.3


def test_image_carrying_requests_are_refused_before_any_call(tmp_path):
    llm = RecordingLLM()
    coordinator, _adapter = make_coordinator(tmp_path, llm)
    with pytest.raises(ValueError):
        coordinator.quote_prompt(
            {"mode": "contextual-v2", "prompt": "the look", "images": ["asset-1", "asset-2"]},
            origin=ORIGIN,
        )
    assert llm.calls == []
