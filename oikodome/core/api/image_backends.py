# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image generation backends: Draw Things (local SD API) and any
OpenAI-compatible Images API.

No bpy. Both backends speak one request shape and return image bytes,
so the job flow above them never learns which backend ran. The two
shapes differ in exactly one place that matters: references. Draw
Things img2img takes one init image plus a denoising strength; the
Images API edits call takes up to sixteen images plus an optional
mask. Text-to-image takes no references on either backend; a style
reference goes through img2img or edits with a prompt saying what to
keep, never through a faked reference slot.

Errors mirror the LLM client: an unreachable endpoint, a non-success
status, or a malformed reply, none of which ever carries a response
body or an API key. The Images API key travels in memory only (the
adapter holds it, never an estimate payload or a job record).
"""

import base64
import binascii
from dataclasses import dataclass, field

from .llm_client import (
    HttpClient,
    HttpError,
    HttpProtocolError,
    HttpUnreachable,
    classify_endpoint,
)


class ImageError(RuntimeError):
    """Safe text for UI and worker boundaries; never a response body or a key."""


class ImageUnreachable(ImageError):
    """No HTTP reply arrived: a timeout, a refused or a dropped connection."""

    def __init__(self):
        super().__init__("Could not reach the image endpoint")


class ImageStatusError(ImageError):
    """The endpoint replied with a non-success HTTP status; the body stays hidden."""

    def __init__(self, status_code):
        super().__init__(f"The image endpoint returned HTTP {status_code}")
        self.status_code = status_code

    def __reduce__(self):
        return type(self), (self.status_code,)


class ImageProtocolError(ImageError):
    """The reply was not the documented image shape."""


def sniff_media_type(data):
    """The image media type from magic bytes, or None for an unrecognized blob."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class ImageRequest:
    """One image job, backend-neutral. Counts and sizes are validated here
    so a backend never has to guess whether its caller checked."""

    prompt: str
    model: str = ""
    negative_prompt: str = ""
    width: int = 1024
    height: int = 1024
    steps: int = 30
    cfg: float = 7.0
    sampler: str = ""
    seed: int = -1
    count: int = 1
    init_images: tuple = field(default_factory=tuple)
    mask: bytes = b""
    denoising_strength: float = 0.7

    def __post_init__(self):
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("Write an image prompt")
        if not isinstance(self.model, str):
            raise ValueError("Model must be text")
        if not isinstance(self.negative_prompt, str):
            raise ValueError("Negative prompt must be text")
        for name, value in (("width", self.width), ("height", self.height)):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if (
            isinstance(self.steps, bool)
            or not isinstance(self.steps, int)
            or not 1 <= self.steps <= 150
        ):
            raise ValueError("Steps must be an integer from 1 to 150")
        if (
            isinstance(self.cfg, bool)
            or not isinstance(self.cfg, (int, float))
            or not 0 <= self.cfg <= 30
        ):
            raise ValueError("CFG must be a number from 0 to 30")
        if not isinstance(self.sampler, str):
            raise ValueError("Sampler must be text")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ValueError("Seed must be an integer")
        if (
            isinstance(self.count, bool)
            or not isinstance(self.count, int)
            or not 1 <= self.count <= 4
        ):
            raise ValueError("Count must be an integer from 1 to 4")
        if not isinstance(self.init_images, tuple) or any(
            not isinstance(image, bytes) or not image for image in self.init_images
        ):
            raise ValueError("Init images must be nonempty bytes")
        if len(self.init_images) > 16:
            raise ValueError("At most 16 init images")
        if not isinstance(self.mask, bytes):
            raise ValueError("Mask must be bytes")
        if (
            isinstance(self.denoising_strength, bool)
            or not isinstance(self.denoising_strength, (int, float))
            or not 0 <= self.denoising_strength <= 1
        ):
            raise ValueError("Denoising strength must be a number from 0 to 1")


def _client(*, api_key="", timeout, transport=None):
    """The shared HTTP shape: no env proxies, no redirects, sanitized
    errors at the call site. The transport itself lives in llm_client
    by repo rule; this module never imports httpx."""
    from .user_agent import user_agent_string

    headers = {"Accept": "application/json", "User-Agent": user_agent_string()}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return HttpClient(headers=headers, timeout=timeout, transport=transport)


def _checked(response, *, expect_json=True):
    """Map one HTTP reply to JSON or raise a sanitized image error."""
    if response.status_code < 200 or response.status_code >= 300:
        raise ImageStatusError(response.status_code)
    try:
        return response.json() if expect_json else response.content
    except HttpProtocolError:
        raise ImageProtocolError("The image endpoint returned an unreadable reply") from None


def _b64_images(payload):
    """Base64 image list from an SD-API reply, decoded or a protocol error."""
    images = payload.get("images") if isinstance(payload, dict) else None
    if not isinstance(images, list) or not images:
        raise ImageProtocolError("The image endpoint returned no images")
    decoded = []
    for image in images:
        if not isinstance(image, str):
            raise ImageProtocolError("The image endpoint returned a malformed image")
        try:
            decoded.append(base64.b64decode(image, validate=True))
        except (binascii.Error, ValueError):
            raise ImageProtocolError("The image endpoint returned a malformed image") from None
    return decoded


def _names(entries, *keys):
    """Model/sampler names from list entries that may be strings or dicts."""
    names = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, str) and entry.strip():
            names.append(entry)
        elif isinstance(entry, dict):
            for key in keys:
                if isinstance(entry.get(key), str) and entry[key].strip():
                    names.append(entry[key])
                    break
    return names


class DrawThingsBackend:
    """Draw Things on loopback, via its Stable-Diffusion-API-compatible
    surface. No auth: the loopback binding is the trust boundary, the
    same story as the local LLM endpoint."""

    def __init__(self, base_url, *, timeout=900.0, transport=None):
        self.base_url = (base_url or "").rstrip("/")
        self._http = _client(timeout=timeout, transport=transport)

    def close(self):
        self._http.close()

    def _post(self, path, payload):
        try:
            response = self._http.post(f"{self.base_url}{path}", json=payload)
        except HttpUnreachable:
            raise ImageUnreachable() from None
        except HttpError:
            raise ImageError("The image request failed before a reply arrived") from None
        return _checked(response)

    def _get(self, path):
        try:
            response = self._http.get(f"{self.base_url}{path}")
        except HttpUnreachable:
            raise ImageUnreachable() from None
        except HttpError:
            raise ImageError("The image request failed before a reply arrived") from None
        return _checked(response)

    def models(self):
        """Checkpoint names from /sdapi/v1/sd-models, or [] when the
        endpoint does not list them."""
        return _names(self._get("/sdapi/v1/sd-models"), "model_name", "title")

    def samplers(self):
        return _names(self._get("/sdapi/v1/samplers"), "name")

    def generate(self, request):
        """txt2img without init images, img2img with exactly one."""
        if len(request.init_images) > 1:
            raise ValueError("Draw Things takes one init image")
        payload = {
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "width": request.width,
            "height": request.height,
            "steps": request.steps,
            "cfg_scale": request.cfg,
            "seed": request.seed,
            "batch_size": request.count,
            "n_iter": 1,
        }
        if request.sampler:
            payload["sampler_name"] = request.sampler
        if request.model:
            payload["override_settings"] = {"sd_model_checkpoint": request.model}
        if request.init_images:
            payload["init_images"] = [base64.b64encode(request.init_images[0]).decode("ascii")]
            payload["denoising_strength"] = request.denoising_strength
            return _b64_images(self._post("/sdapi/v1/img2img", payload))
        return _b64_images(self._post("/sdapi/v1/txt2img", payload))

    def progress(self):
        """Current generation progress 0..1, or None when unknown. Never
        raises: progress is a courtesy, not a result."""
        try:
            payload = self._get("/sdapi/v1/progress")
            value = payload.get("progress") if isinstance(payload, dict) else None
            return float(value) if isinstance(value, (int, float)) else None
        except ImageError:
            return None

    def interrupt(self):
        """Ask a running generation to stop. True when the endpoint
        accepted the interrupt."""
        try:
            self._post("/sdapi/v1/interrupt", {})
            return True
        except ImageError:
            return False


class ImagesApiBackend:
    """Any OpenAI-compatible Images API: generations for text-to-image,
    edits for one or more reference images plus an optional mask.
    There is no image-model list endpoint, so models() is empty and
    the caller types the model id."""

    def __init__(self, base_url, api_key="", *, timeout=900.0, transport=None):
        self.base_url = (base_url or "").rstrip("/")
        self._http = _client(api_key=api_key, timeout=timeout, transport=transport)

    def close(self):
        self._http.close()

    def models(self):
        return []

    def generate(self, request):
        if request.init_images or request.mask:
            return self._edits(request)
        payload = {
            "model": request.model,
            "prompt": request.prompt,
            "size": f"{request.width}x{request.height}",
            "n": request.count,
        }
        try:
            response = self._http.post(f"{self.base_url}/v1/images/generations", json=payload)
        except HttpUnreachable:
            raise ImageUnreachable() from None
        except HttpError:
            raise ImageError("The image request failed before a reply arrived") from None
        return self._decode(_checked(response))

    def _edits(self, request):
        files = [
            ("image[]", (f"image-{index}.png", image, "image/png"))
            for index, image in enumerate(request.init_images)
        ]
        if request.mask:
            files.append(("mask", ("mask.png", request.mask, "image/png")))
        data = {
            "model": request.model,
            "prompt": request.prompt,
            "size": f"{request.width}x{request.height}",
            "n": str(request.count),
        }
        try:
            response = self._http.post(f"{self.base_url}/v1/images/edits", data=data, files=files)
        except HttpUnreachable:
            raise ImageUnreachable() from None
        except HttpError:
            raise ImageError("The image request failed before a reply arrived") from None
        return self._decode(_checked(response))

    def _decode(self, payload):
        """b64_json images from an Images API reply. A URL-only reply
        is a protocol error: Oikodome never fetches result URLs, so a
        server that returns URLs instead of bytes cannot serve it."""
        entries = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(entries, list) or not entries:
            raise ImageProtocolError("The image endpoint returned no images")
        decoded = []
        for entry in entries:
            blob = entry.get("b64_json") if isinstance(entry, dict) else None
            if not isinstance(blob, str):
                raise ImageProtocolError("The image endpoint returned no image bytes")
            try:
                decoded.append(base64.b64decode(blob, validate=True))
            except (binascii.Error, ValueError):
                raise ImageProtocolError("The image endpoint returned a malformed image") from None
        return decoded


def classify_image_endpoint(base_url):
    """The D3 classification, shared with the LLM lanes."""
    return classify_endpoint(base_url)
