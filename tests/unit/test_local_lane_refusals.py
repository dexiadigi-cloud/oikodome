# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""What every non-text lane does on the local provider: a clean refusal.

Phase 0 local mode generates text only (Blockout plans and Prompt
Spark). The hosted product's other lanes - PBR texture sets, concept
meshes, HDRI panoramas, image projection, previz video, audio, film
workflows, hosted fine-tuned model catalogs - must never crash,
hang, or fake a result when a user reaches them in local mode. They
raise AdapterError with one plain sentence, before any network call.
These tests pin that behaviour lane by lane.
"""

import pytest

from oikodome.core.api.adapter_types import AdapterError
from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LLM_MODEL_ID, LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobStore

ORIGIN = JobOrigin("file", "scene", "revision", "object")
MESSAGE = "not available from the local provider"


class SilentLLM:
    """Any chat call from a refusal path is a test failure."""

    def chat(self, *args, **kwargs):
        raise AssertionError("a refused lane reached the LLM")

    def close(self):
        pass


def make_adapter(tmp_path):
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    return LocalAdapter(
        config, online=lambda: True, state_dir=tmp_path / "state", client=SilentLLM()
    )


def test_only_the_llm_model_exists(tmp_path):
    adapter = make_adapter(tmp_path)
    assert adapter.model(LLM_MODEL_ID)["id"] == LLM_MODEL_ID
    for media_model in ("model_image-pro", "model_video-x", "model_mesh-x", "model_audio-x"):
        with pytest.raises(AdapterError):
            adapter.model(media_model)


def test_media_model_quote_fails_cleanly_through_the_coordinator(tmp_path):
    adapter = make_adapter(tmp_path)
    scope = JobScope(adapter.base_url, adapter.account_id, None, None)
    coordinator = JobCoordinator(adapter, JobStore(tmp_path / "jobs.sqlite3", scope))
    with pytest.raises(AdapterError) as caught:
        coordinator.quote_model("model_image-pro", {"prompt": "a PBR oak texture"}, origin=ORIGIN)
    assert "local provider" in str(caught.value)


def test_model_catalog_lists_exactly_the_local_model(tmp_path):
    # Not a refusal: the picker honestly shows the one model the local
    # provider can run, and hosted/fine-tuned catalogs simply are not
    # there. The wider catalog lanes below still refuse.
    adapter = make_adapter(tmp_path)
    assert [record["id"] for record in adapter.models()] == [LLM_MODEL_ID]
    assert adapter.recent_jobs() == []


@pytest.mark.parametrize(
    "lane",
    [
        "workflows",  # film and recipe pipelines
        "teams",
        "job_page",
    ],
)
def test_catalog_and_pipeline_lanes_refuse(tmp_path, lane):
    adapter = make_adapter(tmp_path)
    with pytest.raises(AdapterError) as caught:
        getattr(adapter, lane)()
    assert MESSAGE in str(caught.value)


def test_workflow_estimate_and_decision_refuse(tmp_path):
    adapter = make_adapter(tmp_path)
    with pytest.raises(AdapterError):
        adapter.estimate_workflow({"id": "workflow-x"}, {})
    with pytest.raises(AdapterError):
        adapter.workflow_decision("job-x", True)
    with pytest.raises(AdapterError):
        adapter.workflow("workflow-x")


def test_upload_lanes_refuse(tmp_path):
    # Image inputs for texture, projection and panorama lanes enter
    # through uploads; all of them refuse before any byte moves.
    adapter = make_adapter(tmp_path)
    with pytest.raises(AdapterError):
        adapter.create_upload()
    for lane in ("upload", "complete_upload"):
        with pytest.raises(AdapterError) as caught:
            getattr(adapter, lane)("upload-x")
        assert MESSAGE in str(caught.value)


def test_image_inputs_to_the_llm_model_refuse_at_estimate(tmp_path):
    adapter = make_adapter(tmp_path)
    record = adapter.model(LLM_MODEL_ID)
    with pytest.raises(ValueError):
        adapter.estimate_model(
            record, {"instruction": "describe this", "images": [{"fileId": "asset-1"}]}
        )


def test_text_inputs_do_reach_the_llm_model(tmp_path):
    # The text lane that custom and local setups legitimately use:
    # extra text inputs join the instruction instead of refusing.
    class EchoLLM:
        def __init__(self):
            self.users = []

        def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
            self.users.append(user)
            return "ok"

        def close(self):
            pass

    echo = EchoLLM()
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(config, online=lambda: True, state_dir=tmp_path / "s2", client=echo)
    scope = JobScope(adapter.base_url, adapter.account_id, None, None)
    coordinator = JobCoordinator(adapter, JobStore(tmp_path / "jobs2.sqlite3", scope))
    quote = coordinator.quote_model(
        LLM_MODEL_ID,
        {"instruction": "Summarise.", "textInputs": ["first note", "second note"]},
        origin=ORIGIN,
    )
    prepared = coordinator.prepare_quote(quote)
    coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="model",
        target_id=LLM_MODEL_ID,
        payload=prepared.estimate.payload,
    )
    assert "first note" in echo.users[0]
    assert "second note" in echo.users[0]
