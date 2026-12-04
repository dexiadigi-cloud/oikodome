# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw Things and Images API backends, against recorded HTTP transports.

No network: every test runs through httpx MockTransport, so the
request shapes (paths, fields, multipart parts) and the error mapping
are asserted exactly, not approximated."""

import base64
import json

import httpx
import pytest

from oikodome.core.api.image_backends import (
    DrawThingsBackend,
    ImageProtocolError,
    ImageRequest,
    ImagesApiBackend,
    ImageStatusError,
    ImageUnreachable,
    sniff_media_type,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
PNG_B64 = base64.b64encode(PNG).decode("ascii")


def drawthings_transport(seen):
    def handler(request):
        seen.append(request)
        path = request.url.path
        if path == "/sdapi/v1/txt2img":
            return httpx.Response(200, json={"images": [PNG_B64]})
        if path == "/sdapi/v1/img2img":
            return httpx.Response(200, json={"images": [PNG_B64, PNG_B64]})
        if path == "/sdapi/v1/sd-models":
            return httpx.Response(
                200, json=[{"model_name": "z-image-turbo"}, {"title": "flux-dev"}]
            )
        if path == "/sdapi/v1/samplers":
            return httpx.Response(200, json=[{"name": "Euler"}, "DPM++ 2M"])
        if path == "/sdapi/v1/progress":
            return httpx.Response(200, json={"progress": 0.5})
        if path == "/sdapi/v1/interrupt":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"detail": "unknown"})

    return httpx.MockTransport(handler)


def images_api_transport(seen):
    def handler(request):
        seen.append(request)
        if request.url.path in {"/v1/images/generations", "/v1/images/edits"}:
            return httpx.Response(200, json={"data": [{"b64_json": PNG_B64}]})
        return httpx.Response(404, json={"error": "unknown"})

    return httpx.MockTransport(handler)


# -- request validation -------------------------------------------------------


def test_image_request_validation():
    with pytest.raises(ValueError):
        ImageRequest(prompt="  ")
    with pytest.raises(ValueError):
        ImageRequest(prompt="x", count=0)
    with pytest.raises(ValueError):
        ImageRequest(prompt="x", count=5)
    with pytest.raises(ValueError):
        ImageRequest(prompt="x", steps=0)
    with pytest.raises(ValueError):
        ImageRequest(prompt="x", denoising_strength=1.5)
    with pytest.raises(ValueError):
        ImageRequest(prompt="x", init_images=(b"a",) * 17)
    assert ImageRequest(prompt="x").count == 1


def test_sniff_media_type():
    assert sniff_media_type(PNG) == "image/png"
    assert sniff_media_type(b"\xff\xd8\xff\xe0" + b"\x00" * 10) == "image/jpeg"
    assert sniff_media_type(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 10) == "image/webp"
    assert sniff_media_type(b"not an image") is None


# -- Draw Things --------------------------------------------------------------


def test_drawthings_txt2img_shape_and_bytes():
    seen = []
    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=drawthings_transport(seen))
    images = backend.generate(ImageRequest(prompt="a courtyard", count=1, seed=7))
    assert images == [PNG]
    request = seen[0]
    assert request.url.path == "/sdapi/v1/txt2img"
    body = json.loads(request.content)
    assert body["prompt"] == "a courtyard"
    assert body["batch_size"] == 1 and body["seed"] == 7
    assert "init_images" not in body


def test_drawthings_img2img_shape_and_count():
    seen = []
    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=drawthings_transport(seen))
    images = backend.generate(
        ImageRequest(prompt="restyle", init_images=(PNG,), denoising_strength=0.6)
    )
    assert images == [PNG, PNG]
    body = json.loads(seen[0].content)
    assert body["init_images"] == [PNG_B64]
    assert body["denoising_strength"] == 0.6


def test_drawthings_lists_models_and_samplers():
    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=drawthings_transport([]))
    assert backend.models() == ["z-image-turbo", "flux-dev"]
    assert backend.samplers() == ["Euler", "DPM++ 2M"]


def test_drawthings_progress_and_interrupt():
    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=drawthings_transport([]))
    assert backend.progress() == 0.5
    assert backend.interrupt() is True


def test_drawthings_errors_are_sanitized():
    def handler(request):
        if request.url.path == "/sdapi/v1/txt2img":
            return httpx.Response(500, json={"detail": "secret boom"})
        return httpx.Response(200, json={"images": [PNG_B64]})

    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=httpx.MockTransport(handler))
    with pytest.raises(ImageStatusError) as caught:
        backend.generate(ImageRequest(prompt="x"))
    assert "secret boom" not in str(caught.value)
    assert caught.value.status_code == 500

    def failing(request):
        raise httpx.ConnectError("refused", request=request)

    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=httpx.MockTransport(failing))
    with pytest.raises(ImageUnreachable):
        backend.generate(ImageRequest(prompt="x"))

    def empty(request):
        return httpx.Response(200, json={"images": []})

    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=httpx.MockTransport(empty))
    with pytest.raises(ImageProtocolError):
        backend.generate(ImageRequest(prompt="x"))


def test_drawthings_rejects_two_init_images():
    backend = DrawThingsBackend("http://127.0.0.1:7860", transport=drawthings_transport([]))
    with pytest.raises(ValueError):
        backend.generate(ImageRequest(prompt="x", init_images=(PNG, PNG)))


# -- Images API ---------------------------------------------------------------


def test_images_api_generations_shape_and_key():
    seen = []
    backend = ImagesApiBackend(
        "https://api.openai.com",
        "test-key-123",
        transport=images_api_transport(seen),
    )
    images = backend.generate(
        ImageRequest(prompt="a lamp", model="gpt-image-1", width=1024, height=1024)
    )
    assert images == [PNG]
    request = seen[0]
    assert request.url.path == "/v1/images/generations"
    assert request.headers["Authorization"] == "Bearer test-key-123"
    body = json.loads(request.content)
    assert body == {
        "model": "gpt-image-1",
        "prompt": "a lamp",
        "size": "1024x1024",
        "n": 1,
    }
    assert backend.models() == []


def test_images_api_edits_send_images_and_mask():
    seen = []
    backend = ImagesApiBackend("https://api.openai.com", "k", transport=images_api_transport(seen))
    images = backend.generate(
        ImageRequest(prompt="combine them", model="gpt-image-1", init_images=(PNG, PNG), mask=PNG)
    )
    assert images == [PNG]
    request = seen[0]
    assert request.url.path == "/v1/images/edits"
    assert "multipart/form-data" in request.headers["Content-Type"]
    body = request.content
    assert b"combine them" in body
    assert body.count(PNG) >= 3  # two images plus the mask


def test_images_api_url_only_reply_is_a_protocol_error():
    def handler(request):
        return httpx.Response(200, json={"data": [{"url": "https://example.invalid/x.png"}]})

    backend = ImagesApiBackend(
        "https://api.openai.com", "k", transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ImageProtocolError):
        backend.generate(ImageRequest(prompt="x", model="m"))
