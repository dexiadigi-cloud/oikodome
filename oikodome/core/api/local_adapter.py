# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local provider adapter: the job-adapter seam backed by an LLM endpoint.

No bpy. Where SDKAdapter speaks to the hosted Oikodome API, this adapter
speaks to the user's own OpenAI-compatible endpoint through LLMClient and
keeps every job and result on the user's machine. It implements the
JobAdapter surface the coordinator relies on for the three operations the
local provider serves:

- "prompt" (Prompt Spark): the configured LLM writes the prompts.
- "translate": the configured LLM translates to English.
- "model" for the one synthetic model record, model_oikodome-llm
  (Blockout): the reply text is stored as a local text asset and read
  back through the same asset shape the hosted path uses.
- "image": Draw Things on loopback or an OpenAI-compatible Images
  API. The reply images are stored as local image assets and read
  back through the same asset shape. An Images API key is held in
  memory only, never in an estimate payload or a job record.

Estimates are issued and consumed exactly like the SDK adapter's, with a
cost of zero: nothing is metered, but the quote, approve and submit
ordering the coordinator enforces stays identical, so the hosted path
and the local path share one audit trail in the job store. Jobs complete
inside submit (a local call has no queue to poll), are persisted as JSON
under the state directory the caller supplies, and survive restarts: a
fresh adapter over the same directory serves the same jobs and assets.

Hosted-only lanes (catalogs, collections, uploads, workflows, decisions)
raise AdapterError. Nothing here ever contacts the hosted API.
"""

import copy
import json
import os
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path
from weakref import WeakValueDictionary

from ..scene.prompt_spark import spark_messages, translate_messages
from ..schema.forms import prepare_run, record_schema
from .adapter_types import AdapterError, Estimate
from .image_backends import (
    DrawThingsBackend,
    ImageError,
    ImageRequest,
    ImagesApiBackend,
    sniff_media_type,
)
from .llm_client import LLMClient, LLMError, classify_endpoint

ACCOUNT_ID = "local-llm"
LLM_MODEL_ID = "model_oikodome-llm"

# Prompt Spark modes, mirrored from the SDK adapter's estimate contract.
_PROMPT_MODES = frozenset(
    {
        "camera-language",
        "completion",
        "contextual",
        "contextual-v2",
        "image-editing",
        "inventive",
        "structured",
    }
)
_ACTIVE_STATUSES = frozenset({"pending", "queued", "warming-up", "in-progress", "finalizing"})


def _identifier(value):
    """The opaque-identity rule job and asset IDs must satisfy (no paths)."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 256
        or any(char.isspace() or ord(char) < 32 for char in value)
        or any(char in value for char in "/\\?#")
    ):
        raise ValueError("Use a nonempty opaque identity, not a path, URL or credential")
    return value


def _model_record(model_id):
    """The one model the local provider serves, in the hosted record shape.

    The input schema mirrors the hosted Oikodome LLM record so the shared
    form preparation, reference checks and Blockout parameter building all
    work unchanged. Two fields carry local meaning: "model" can only be
    the configured endpoint model, and "thinkingLevel" maps onto the
    client: "none" (the default) runs with thinking off, any other level
    lets the model reason.
    """
    return {
        "id": LLM_MODEL_ID,
        "name": "Local LLM",
        "shortDescription": "Text generation on the LLM endpoint you configured.",
        "type": "custom",
        "privacy": "private",
        "capabilities": ["txt2txt"],
        "status": "trained",
        "tags": ["Text", "llm", "local", "tool"],
        "inputs": [
            {
                "description": "Main instruction or prompt for the AI",
                "label": "Instruction",
                "maxLength": 100000,
                "name": "instruction",
                "costImpact": False,
                "prompt": True,
                "required": {"always": True},
                "type": "string",
                "promptSpark": True,
            },
            {
                "description": "Additional text context (documents, examples, data)",
                "default": [],
                "label": "Text Inputs",
                "maxLength": 10,
                "name": "textInputs",
                "costImpact": False,
                "prompt": True,
                "type": "string_array",
            },
            {
                "description": "Images for vision analysis (not supported locally yet)",
                "default": [],
                "kind": "image",
                "label": "Images",
                "maxLength": 10,
                "name": "images",
                "costImpact": False,
                "parent": True,
                "type": "file_array",
            },
            {
                "description": "How many distinct results to generate",
                "default": 1,
                "label": "Number of Results",
                "max": 5,
                "min": 1,
                "name": "numOutputs",
                "costImpact": False,
                "step": 1,
                "type": "number",
            },
            {
                "allowedValues": [model_id],
                "description": "The model the configured endpoint serves",
                "default": model_id,
                "label": "Model",
                "name": "model",
                "costImpact": False,
                "type": "string",
            },
            {
                "allowedValues": ["none", "low", "medium", "high"],
                "description": "Whether the local model reasons before answering",
                "default": "none",
                "label": "Thinking Level",
                "name": "thinkingLevel",
                "costImpact": False,
                "type": "string",
            },
        ],
        "uiConfig": {},
        "parameters": {},
    }


class LocalAdapter:
    """One configured LLM endpoint, one state directory, no hosted account.

    The caller supplies its online-access predicate, like the SDK adapter.
    It is consulted only for public endpoints: loopback and private-LAN
    endpoints are local by the D3 rule and are always allowed, so local
    work continues with Blender's Online Access off.
    """

    def __init__(self, config, *, online, state_dir, client=None, image_transport=None):
        if not callable(online):
            raise TypeError("An online-access predicate is required")
        self._config = config
        self._client = client if client is not None else LLMClient(config)
        self._online = online
        self._base_url = config.base_url
        self._scope = object()
        self._closed = False
        self._estimate_lock = threading.RLock()
        self._estimates = WeakValueDictionary()
        self._file_lock = threading.RLock()
        self._image_transport = image_transport
        self._image_keys = {}
        root = Path(state_dir)
        self._jobs_dir = root / "local-jobs"
        self._assets_dir = root / "local-assets"
        self._staging_dir = root / "local-image-staging"
        self._jobs_dir.mkdir(parents=True, exist_ok=True)
        self._assets_dir.mkdir(parents=True, exist_ok=True)
        self._staging_dir.mkdir(parents=True, exist_ok=True)

    @property
    def base_url(self):
        return self._base_url

    @property
    def account_id(self):
        return ACCOUNT_ID

    @property
    def project_id(self):
        return None

    @property
    def team_id(self):
        return None

    def close(self):
        with self._estimate_lock:
            self._estimates.clear()
            self._image_keys.clear()
            self._closed = True
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def network_allowed(self):
        if classify_endpoint(self._base_url) == "local":
            return True
        return bool(self._online())

    # -- catalog surface the coordinator's metadata reads use -----------

    def model(self, identifier):
        if identifier != LLM_MODEL_ID:
            raise AdapterError("The local provider serves only its configured LLM model")
        return _model_record(self._config.model)

    def models(self, *, privacy="public", max_pages=100):
        return [self.model(LLM_MODEL_ID)]

    # -- estimates --------------------------------------------------------

    def _estimate(self, operation, target_id, payload):
        try:
            payload_json = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError):
            raise ValueError("Parameters must contain finite JSON values") from None
        estimate = Estimate(
            operation,
            target_id,
            None,
            Decimal(0),
            payload_json,
            b'{"creativeUnitsCost": 0}',
            self._scope,
            time.monotonic(),
            0,
        )
        with self._estimate_lock:
            self._estimates[id(estimate)] = estimate
        return estimate

    def owns_estimate(self, estimate):
        with self._estimate_lock:
            return (
                not self._closed
                and isinstance(estimate, Estimate)
                and self._estimates.get(id(estimate)) is estimate
            )

    def estimate_prompt(self, parameters):
        """Quote a Prompt Spark request locally; validates like the SDK's.

        Image references are refused here, at quote time: the local
        provider is text-only, and a quote that cannot be served must
        never reach the approve step.
        """
        if not isinstance(parameters, dict) or parameters.keys() - {
            "mode",
            "prompt",
            "modelId",
            "images",
            "numResults",
        }:
            raise ValueError("Unsupported Prompt Spark parameters")
        payload = copy.deepcopy(parameters)
        mode = payload.get("mode")
        if not isinstance(mode, str) or mode not in _PROMPT_MODES:
            raise ValueError("Choose a supported Prompt Spark mode")
        count = payload.setdefault("numResults", 1)
        if type(count) is not int or not 1 <= count <= 5:
            raise ValueError("Prompt result count must be an integer from 1 to 5")
        if "prompt" in payload and not isinstance(payload["prompt"], str):
            raise ValueError("Prompt must be text")
        if "modelId" in payload:
            _identifier(payload["modelId"])
        if payload.get("images"):
            raise ValueError("The local provider is text-only; image references are refused")
        return self._estimate("prompt", "prompt", payload)

    def estimate_translate(self, parameters):
        """Quote English translation locally; validates like the SDK's."""
        if (
            not isinstance(parameters, dict)
            or set(parameters) != {"prompt"}
            or not isinstance(parameters["prompt"], str)
            or not parameters["prompt"].strip()
        ):
            raise ValueError("Provide only the nonempty prompt to translate")
        return self._estimate("translate", "translate", dict(parameters))

    def set_image_key(self, base_url, api_key):
        """Hold an Images API key in memory for one base URL, never on
        disk: estimate payloads and job records carry the base URL,
        never the key. An empty key forgets the URL's key."""
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("Use an image base URL")
        if not isinstance(api_key, str):
            raise ValueError("API key must be text")
        normalized = base_url.rstrip("/")
        if api_key:
            self._image_keys[normalized] = api_key
        else:
            self._image_keys.pop(normalized, None)

    def estimate_image(self, parameters):
        """Quote an image job locally. Reference images arrive as staged
        file names under the state directory (the Blender layer copies
        the checked bytes there first), never as raw bytes in the
        payload, so the persisted estimate stays small and auditable."""
        from urllib.parse import urlsplit

        if not isinstance(parameters, dict) or parameters.keys() - {
            "backend",
            "baseUrl",
            "model",
            "prompt",
            "negativePrompt",
            "width",
            "height",
            "steps",
            "cfg",
            "sampler",
            "seed",
            "count",
            "denoisingStrength",
            "initImages",
            "mask",
        }:
            raise ValueError("Unsupported image parameters")
        backend = parameters.get("backend")
        if backend not in {"drawthings", "images-api"}:
            raise ValueError("Choose a supported image backend")
        base_url = parameters.get("baseUrl")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("Use an image base URL")
        url = urlsplit(base_url)
        if url.scheme not in {"http", "https"} or not url.hostname:
            raise ValueError("Use an http or https image base URL with a host")
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("The image base URL must not carry credentials, a query or a fragment")
        if url.scheme == "http" and classify_endpoint(base_url) != "local":
            raise ValueError("Plain HTTP is only allowed for local endpoints")
        if not isinstance(parameters.get("model"), str):
            raise ValueError("Model must be text")
        if not isinstance(parameters.get("prompt"), str) or not parameters["prompt"].strip():
            raise ValueError("Write an image prompt")
        if not isinstance(parameters.get("negativePrompt", ""), str):
            raise ValueError("Negative prompt must be text")
        if not isinstance(parameters.get("sampler", ""), str):
            raise ValueError("Sampler must be text")
        for name in ("width", "height"):
            value = parameters.get(name, 1024)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        steps = parameters.get("steps", 30)
        if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= 150:
            raise ValueError("Steps must be an integer from 1 to 150")
        cfg = parameters.get("cfg", 7.0)
        if isinstance(cfg, bool) or not isinstance(cfg, (int, float)) or not 0 <= cfg <= 30:
            raise ValueError("CFG must be a number from 0 to 30")
        seed = parameters.get("seed", -1)
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("Seed must be an integer")
        count = parameters.get("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 4:
            raise ValueError("Count must be an integer from 1 to 4")
        denoising = parameters.get("denoisingStrength", 0.7)
        if (
            isinstance(denoising, bool)
            or not isinstance(denoising, (int, float))
            or not 0 <= denoising <= 1
        ):
            raise ValueError("Denoising strength must be a number from 0 to 1")
        init_images = parameters.get("initImages") or []
        if not isinstance(init_images, list) or any(
            not isinstance(name, str) for name in init_images
        ):
            raise ValueError("Init images must be staged file names")
        if backend == "drawthings" and len(init_images) > 1:
            raise ValueError("Draw Things takes one init image")
        if backend == "images-api" and len(init_images) > 16:
            raise ValueError("At most 16 init images")
        mask = parameters.get("mask")
        if mask is not None and not isinstance(mask, str):
            raise ValueError("Mask must be a staged file name")
        if backend == "drawthings" and mask is not None:
            raise ValueError("Draw Things takes no mask")
        if backend == "images-api" and mask is not None and not init_images:
            raise ValueError("A mask needs at least one init image")
        payload = dict(parameters)
        payload.setdefault("negativePrompt", "")
        payload.setdefault("sampler", "")
        payload.setdefault("width", 1024)
        payload.setdefault("height", 1024)
        payload.setdefault("steps", 30)
        payload.setdefault("cfg", 7.0)
        payload.setdefault("seed", -1)
        payload.setdefault("count", 1)
        payload.setdefault("denoisingStrength", 0.7)
        payload.setdefault("initImages", [])
        payload.setdefault("mask", None)
        return self._estimate("image", parameters.get("model") or backend, payload)

    def prepare_model(self, record, parameters):
        """Return the exact (target, payload) `estimate_model` would quote."""
        if record.get("type") != "custom" or record.get("parentModelId") or record.get("runs_as"):
            raise ValueError("Trained-model routing requires a verified REST schema contract")
        return prepare_run(
            _identifier(record.get("id")), record_schema("model", record), parameters
        )

    def estimate_model(self, record, parameters):
        target, payload = self.prepare_model(record, parameters)
        if payload.get("images"):
            raise ValueError("The local provider is text-only; image inputs are refused")
        return self._estimate("model", target, payload)

    # -- submission ---------------------------------------------------------

    def submit_estimate(self, estimate, *, before_send):
        """Coordinator-only dispatch: claim in before_send, then run locally.

        Mirrors the SDK adapter's ordering: the estimate is consumed once,
        the durable claim commits inside before_send, and only then does
        the work happen. A failed LLM call is a completed submission whose
        job failed, never an unknown outcome: the persisted job reports
        status "failure" and the coordinator records it as failed.
        """
        with self._estimate_lock:
            if not self.owns_estimate(estimate):
                raise ValueError("Use an unchanged, unused estimate issued by this active client")
            if not callable(before_send):
                raise TypeError("A durable submission claim callback is required")
            if not self.network_allowed():
                raise AdapterError("Online access is disabled")
            before_send()
            del self._estimates[id(estimate)]
        job_id = "local-" + uuid.uuid4().hex
        job = self._execute(job_id, estimate.operation, estimate.target_id, estimate.payload)
        self._save_job(job)
        return job

    def _execute(self, job_id, operation, target_id, payload):
        try:
            if operation == "prompt":
                return self._execute_prompt(job_id, payload)
            if operation == "translate":
                return self._execute_translate(job_id, payload)
            if operation == "model":
                return self._execute_model(job_id, target_id, payload)
            if operation == "image":
                return self._execute_image(job_id, target_id, payload)
        except (LLMError, ImageError) as error:
            job_type = {
                "prompt": "generate-prompt",
                "translate": "translate",
                "model": "custom",
                "image": "image",
            }[operation]
            return {
                "jobId": job_id,
                "status": "failure",
                "jobType": job_type,
                "metadata": {"input": copy.deepcopy(payload)},
                "error": str(error),
            }
        raise AdapterError("Unsupported local operation")

    def _execute_prompt(self, job_id, payload):
        # The mode templates in core/scene/prompt_spark.py do the prompt
        # engineering the hosted service does server-side; one chat call
        # per requested result, each with its own variation step.
        prompts = []
        for index in range(payload["numResults"]):
            system, user, temperature = spark_messages(
                payload["mode"],
                payload.get("prompt") or "",
                model_id=payload.get("modelId"),
                index=index,
            )
            prompts.append(self._client.chat(system, user, thinking=False, temperature=temperature))
        job_type = (
            "image-prompt-editing" if payload.get("mode") == "image-editing" else "generate-prompt"
        )
        return {
            "jobId": job_id,
            "status": "success",
            "jobType": job_type,
            "metadata": {"input": copy.deepcopy(payload), "output": {"prompts": prompts}},
        }

    def _execute_translate(self, job_id, payload):
        system, user, temperature = translate_messages(payload["prompt"])
        text = self._client.chat(system, user, thinking=False, temperature=temperature)
        return {
            "jobId": job_id,
            "status": "success",
            "jobType": "translate",
            "metadata": {"input": copy.deepcopy(payload), "output": {"translation": text}},
        }

    def _execute_model(self, job_id, target_id, payload):
        if payload.get("images"):
            return {
                "jobId": job_id,
                "status": "failure",
                "jobType": "custom",
                "metadata": {"input": copy.deepcopy(payload)},
                "error": "The local provider is text-only; image inputs are refused",
            }
        instruction = payload.get("instruction") or ""
        context = payload.get("textInputs") or []
        user = "\n\n".join([instruction, *context]) if context else instruction
        thinking = payload.get("thinkingLevel", "none") != "none"
        asset_ids = []
        for _ in range(int(payload.get("numOutputs", 1))):
            text = self._client.chat(None, user, thinking=thinking)
            asset_id = "local-asset-" + uuid.uuid4().hex
            self._save_asset(asset_id, text)
            asset_ids.append(asset_id)
        metadata_input = {"modelId": target_id}
        metadata_input.update(copy.deepcopy(payload))
        return {
            "jobId": job_id,
            "status": "success",
            "jobType": "custom",
            "metadata": {"input": metadata_input, "assetIds": asset_ids},
        }

    # -- image execution ----------------------------------------------------

    def _image_backend(self, backend, base_url):
        """The backend for one image job. The Images API key comes from
        memory (set_image_key), never from the payload: a persisted
        estimate or job record must never hold it."""
        normalized = (base_url or "").rstrip("/")
        if backend == "drawthings":
            return DrawThingsBackend(base_url, transport=self._image_transport)
        if backend == "images-api":
            key = self._image_keys.get(normalized, "")
            if not key:
                raise ImageError("Add the image API key in Preferences")
            return ImagesApiBackend(base_url, key, transport=self._image_transport)
        raise AdapterError("Unsupported local operation")

    def _staged_bytes(self, name):
        """Bytes for one staged reference name. The name is an opaque
        identity, never a path: anything with a separator is refused
        before it touches the filesystem."""
        _identifier(name)
        path = self._staging_dir / name
        try:
            with self._file_lock:
                return path.read_bytes()
        except FileNotFoundError:
            raise ImageError("The staged reference image is missing") from None
        except OSError:
            raise ImageError("The staged reference image could not be read") from None

    def _save_image_asset(self, asset_id, data):
        """One image asset file. The extension follows the sniffed media
        type, so asset() and the manifest both describe the real bytes."""
        _identifier(asset_id)
        media = sniff_media_type(data)
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(media)
        if ext is None:
            raise ImageError("The image endpoint returned an unrecognized image")
        self._write_atomic(self._assets_dir / f"{asset_id}.{ext}", data)
        return media

    def _execute_image(self, job_id, target_id, payload):
        init_images = tuple(self._staged_bytes(name) for name in payload.get("initImages") or [])
        mask = self._staged_bytes(payload["mask"]) if payload.get("mask") else b""
        request = ImageRequest(
            prompt=payload["prompt"],
            model=payload.get("model") or "",
            negative_prompt=payload.get("negativePrompt") or "",
            width=payload.get("width", 1024),
            height=payload.get("height", 1024),
            steps=payload.get("steps", 30),
            cfg=payload.get("cfg", 7.0),
            sampler=payload.get("sampler") or "",
            seed=payload.get("seed", -1),
            count=payload.get("count", 1),
            init_images=init_images,
            mask=mask,
            denoising_strength=payload.get("denoisingStrength", 0.7),
        )
        backend = self._image_backend(payload["backend"], payload["baseUrl"])
        try:
            images = backend.generate(request)
        finally:
            backend.close()
        asset_ids, media_types = [], []
        for data in images:
            asset_id = "local-asset-" + uuid.uuid4().hex
            media_types.append(self._save_image_asset(asset_id, data))
            asset_ids.append(asset_id)
        return {
            "jobId": job_id,
            "status": "success",
            "jobType": "image",
            "metadata": {
                "input": copy.deepcopy(payload),
                "assetIds": asset_ids,
                "mediaTypes": media_types,
            },
        }

    # -- reads --------------------------------------------------------------

    def job(self, identifier, *, retry=True):
        _identifier(identifier)
        with self._file_lock:
            path = self._jobs_dir / f"{identifier}.json"
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                raise AdapterError("The local job is not in this state directory") from None
            except (OSError, ValueError):
                raise AdapterError("The local job record could not be read") from None

    def asset(self, identifier, *, original_assets=False, retry=True):
        _identifier(identifier)
        with self._file_lock:
            path = self._assets_dir / f"{identifier}.txt"
            try:
                text = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                text = None
            except OSError:
                raise AdapterError("The local asset could not be read") from None
        if text is not None:
            return {
                "id": identifier,
                "status": "success",
                "kind": "text",
                "mimeType": "text/plain",
                "properties": {
                    "hasFullPreview": True,
                    "preview": text,
                    "size": len(text.encode("utf-8")),
                },
            }
        for ext, mime in (
            ("png", "image/png"),
            ("jpg", "image/jpeg"),
            ("webp", "image/webp"),
        ):
            try:
                size = (self._assets_dir / f"{identifier}.{ext}").stat().st_size
            except OSError:
                continue
            return {
                "id": identifier,
                "status": "success",
                "kind": "image",
                "mimeType": mime,
                "properties": {"size": size},
            }
        raise AdapterError("The local asset is not in this state directory") from None

    def asset_bytes(self, identifier):
        """Raw bytes for one local image asset. Text assets never pass
        through here: the image driver reads only image results."""
        _identifier(identifier)
        for ext in ("png", "jpg", "webp"):
            path = self._assets_dir / f"{identifier}.{ext}"
            try:
                with self._file_lock:
                    return path.read_bytes()
            except FileNotFoundError:
                continue
            except OSError:
                raise AdapterError("The local image asset could not be read") from None
        raise AdapterError("The local asset is not in this state directory") from None

    def asset_records(self, asset_ids):
        records = {}
        for identifier in asset_ids:
            try:
                records[identifier] = self.asset(identifier)
            except AdapterError:
                continue
        return records

    def bulk_assets(self, identifiers):
        return self.asset_records(identifiers)

    def recent_jobs(self, *, job_types=None, workflow_id=None, page_size=100, max_pages=2):
        with self._file_lock:
            paths = sorted(
                self._jobs_dir.glob("local-*.json"), key=lambda path: path.stat().st_mtime
            )
        jobs = []
        for path in reversed(paths):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if job_types is not None and job.get("jobType") not in job_types:
                continue
            jobs.append(job)
            if len(jobs) >= page_size * max_pages:
                break
        return jobs

    def cancel_inference(self, identifier):
        _identifier(identifier)
        try:
            job = self.job(identifier)
        except AdapterError:
            return None
        if job.get("status") in _ACTIVE_STATUSES:
            job["status"] = "canceled"
            self._save_job(job)
        return None

    # -- persistence ----------------------------------------------------------

    def _save_job(self, job):
        _identifier(job["jobId"])
        data = json.dumps(job, ensure_ascii=False, allow_nan=False).encode()
        self._write_atomic(self._jobs_dir / f"{job['jobId']}.json", data)

    def _save_asset(self, asset_id, text):
        _identifier(asset_id)
        self._write_atomic(self._assets_dir / f"{asset_id}.txt", text.encode("utf-8"))

    def _write_atomic(self, path, data):
        with self._file_lock:
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                with open(temporary, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            except BaseException:
                try:
                    temporary.unlink()
                except OSError:
                    pass
                raise

    # -- hosted-only lanes ------------------------------------------------------

    def _hosted_only(self, lane):
        raise AdapterError(f"{lane} are not available from the local provider")

    def workflow(self, identifier, *, retry=True):
        self._hosted_only("Workflows")

    def prepare_workflow(self, record, parameters):
        self._hosted_only("Workflows")

    def estimate_workflow(self, record, parameters):
        self._hosted_only("Workflows")

    def workflow_decision(self, *args, **kwargs):
        self._hosted_only("Workflow decisions")

    def teams(self):
        self._hosted_only("Teams")

    def projects(self, team_id):
        self._hosted_only("Projects")

    def models_bulk(self, identifiers, *, chunk=100):
        self._hosted_only("Model catalog reads")

    def workflows(self, *, privacy="private", max_pages=100):
        self._hosted_only("Workflows")

    def asset_page(self, *, public=False, page_size=40, pagination_token=None, collection_id=None):
        self._hosted_only("Asset catalog reads")

    def search_assets(self, query, *, public=False, limit=40, offset=0):
        self._hosted_only("Asset search")

    def collection(self, identifier):
        self._hosted_only("Collections")

    def collection_page(self, *, page_size=50, pagination_token=None):
        self._hosted_only("Collections")

    def create_collection(self, name):
        self._hosted_only("Collections")

    def add_collection_assets(self, collection_id, asset_ids):
        self._hosted_only("Collections")

    def remove_collection_assets(self, collection_id, asset_ids):
        self._hosted_only("Collections")

    def update_asset_tags(self, asset_id, *, add=(), remove=()):
        self._hosted_only("Asset tags")

    def job_page(self, *, page_size=50, pagination_token=None):
        self._hosted_only("Job catalog reads")

    def jobs(self, **options):
        self._hosted_only("Job catalog reads")

    def create_upload(self, **options):
        self._hosted_only("Uploads")

    def upload(self, identifier):
        self._hosted_only("Uploads")

    def complete_upload(self, identifier):
        self._hosted_only("Uploads")
