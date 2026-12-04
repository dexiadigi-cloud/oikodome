# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image jobs through the local adapter and coordinator.

The flow mirrors the Prompt Spark adapter tests: quote, prepare,
submit, then read the result bytes back through the coordinator.
Reference images arrive as staged files, and the API key never
appears in a persisted estimate or job record."""

import base64
import json

import httpx
import pytest

from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobStore

ORIGIN = JobOrigin("file", "scene", "revision", "object")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
PNG_B64 = base64.b64encode(PNG).decode("ascii")


class DummyLLM:
    def chat(self, *args, **kwargs):
        raise AssertionError("image jobs must not call the LLM")

    def close(self):
        pass


def drawthings_transport(seen):
    def handler(request):
        seen.append(request)
        if request.url.path == "/sdapi/v1/txt2img":
            return httpx.Response(200, json={"images": [PNG_B64]})
        if request.url.path == "/sdapi/v1/img2img":
            return httpx.Response(200, json={"images": [PNG_B64]})
        return httpx.Response(404, json={})

    return httpx.MockTransport(handler)


def make_adapter(tmp_path, transport):
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(
        config,
        online=lambda: True,
        state_dir=tmp_path / "state",
        client=DummyLLM(),
        image_transport=transport,
    )
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    return JobCoordinator(adapter, JobStore(tmp_path / "jobs.sqlite3", scope)), adapter


def submit_image(coordinator, parameters):
    """Quote, prepare, submit; return (record, adapter job dict)."""
    quote = coordinator.quote_image(parameters, origin=ORIGIN)
    prepared = coordinator.prepare_quote(quote)
    record = coordinator.submit(
        prepared,
        origin=ORIGIN,
        operation="image",
        target_id=prepared.estimate.target_id,
        payload=prepared.estimate.payload,
    )
    return record


def run_image_success(tmp_path, transport, parameters):
    """The success path: submit, refresh, load the manifest, return the
    record with its results, mirroring the panel driver's LISTING step."""
    coordinator, adapter = make_adapter(tmp_path, transport)
    record = submit_image(coordinator, parameters)
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    loaded = coordinator.load_results(
        record.intent.request_id, expected_revision=snapshot.record.revision
    )
    return coordinator, adapter, loaded


def test_estimate_image_validation(tmp_path):
    coordinator, _adapter = make_adapter(tmp_path, drawthings_transport([]))
    base = {
        "backend": "drawthings",
        "baseUrl": "http://127.0.0.1:7860",
        "model": "",
        "prompt": "a courtyard",
    }
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "backend": "nope"}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "baseUrl": "http://example.invalid:7860"}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "prompt": "  "}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "count": 5}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "initImages": ["a.png", "b.png"]}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image({**base, "mask": "m.png"}, origin=ORIGIN)
    with pytest.raises(ValueError):
        coordinator.quote_image(
            {
                **base,
                "backend": "images-api",
                "baseUrl": "https://api.openai.com",
                "mask": "m.png",
            },
            origin=ORIGIN,
        )
    quote = coordinator.quote_image(base, origin=ORIGIN)
    assert quote.estimate.cost == 0


def test_drawthings_txt2img_flow_saves_png_assets(tmp_path):
    coordinator, adapter, record = run_image_success(
        tmp_path,
        drawthings_transport([]),
        {
            "backend": "drawthings",
            "baseUrl": "http://127.0.0.1:7860",
            "model": "",
            "prompt": "a courtyard",
        },
    )
    assert record.results
    asset_id = record.results[0].asset.asset_id
    assert record.results[0].asset.media_type == "image/png"
    asset = adapter.asset(asset_id)
    assert asset["kind"] == "image" and asset["mimeType"] == "image/png"
    assert adapter.asset_bytes(asset_id) == PNG
    result = coordinator.read_image_bytes(
        record.intent.request_id,
        expected_revision=record.revision,
        asset_id=asset_id,
    )
    assert result.data == PNG and result.media_type == "image/png"


def test_drawthings_img2img_flow_reads_the_staged_reference(tmp_path):
    seen = []
    staging = tmp_path / "state" / "local-image-staging"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "ref-abc.png").write_bytes(PNG)
    _coordinator, _adapter, record = run_image_success(
        tmp_path,
        drawthings_transport(seen),
        {
            "backend": "drawthings",
            "baseUrl": "http://127.0.0.1:7860",
            "model": "",
            "prompt": "restyle",
            "initImages": ["ref-abc.png"],
        },
    )
    assert record.results
    img2img = [r for r in seen if r.url.path == "/sdapi/v1/img2img"]
    assert img2img
    assert json.loads(img2img[-1].content)["init_images"] == [PNG_B64]


def test_missing_staged_reference_is_a_failure_job(tmp_path):
    coordinator, adapter = make_adapter(tmp_path, drawthings_transport([]))
    record = submit_image(
        coordinator,
        {
            "backend": "drawthings",
            "baseUrl": "http://127.0.0.1:7860",
            "model": "",
            "prompt": "restyle",
            "initImages": ["ref-missing.png"],
        },
    )
    job = adapter.job(record.remote_job_id)
    assert job["status"] == "failure"
    assert "staged" in job["error"]


def test_images_api_missing_key_fails_without_a_request(tmp_path):
    def handler(request):
        raise AssertionError("no request without a key")

    coordinator, adapter = make_adapter(tmp_path, httpx.MockTransport(handler))
    record = submit_image(
        coordinator,
        {
            "backend": "images-api",
            "baseUrl": "https://api.openai.com",
            "model": "gpt-image-1",
            "prompt": "a lamp",
        },
    )
    job = adapter.job(record.remote_job_id)
    assert job["status"] == "failure"
    assert "API key" in job["error"]


def test_images_api_key_is_memory_only(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": PNG_B64}]})

    coordinator, adapter = make_adapter(tmp_path, httpx.MockTransport(handler))
    adapter.set_image_key("https://api.openai.com", "test-key-123")
    record = submit_image(
        coordinator,
        {
            "backend": "images-api",
            "baseUrl": "https://api.openai.com",
            "model": "gpt-image-1",
            "prompt": "a lamp",
        },
    )
    snapshot = coordinator.refresh_remote(
        record.intent.request_id, expected_revision=record.revision
    )
    loaded = coordinator.load_results(
        record.intent.request_id, expected_revision=snapshot.record.revision
    )
    assert loaded.results
    assert seen[-1].headers["Authorization"] == "Bearer test-key-123"
    job_text = (tmp_path / "state" / "local-jobs" / f"{record.remote_job_id}.json").read_text()
    assert "test-key-123" not in job_text
    assert "test-key-123" not in str(loaded.intent)
