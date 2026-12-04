# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Quote-bound image generation on the application-owned job session."""

import time
import uuid
from dataclasses import dataclass, field

import bpy

from ..core.api.errors import OikodomeError
from ..core.api.image_backends import sniff_media_type
from ..core.api.llm_client import classify_endpoint
from ..core.jobs.coordinator import DuplicateRequestError
from ..core.jobs.store import JobState
from . import image_apply

CANCELED = "Image request canceled; nothing was sent"
# A user cancel stops the panel waiting; it cannot unsend a request
# that already went out, so it never claims nothing was sent.
USER_CANCELED = "Canceled; the panel stopped waiting for this job"
BUSY = {"QUOTING", "SUBMITTING", "POLLING", "LISTING", "READING"}
BACKEND_IDS = {"DRAWTHINGS": "drawthings", "IMAGES_API": "images-api"}


def _log_failure(stage, request_id, error):
    """Record an image failure in the Oikodome log; never raises."""
    try:
        from ..core.jobs import olog
        from . import runtime

        olog.log_job_failure(
            runtime.paths().state_dir,
            lane="image",
            stage=stage,
            request_id=request_id,
            error=error,
        )
    except Exception:
        pass


def binding(scene):
    props = scene.oikodome_image
    refs = tuple(
        (slot.source, slot.path, slot.saved_request_id, slot.saved_asset_id)
        for slot in props.references
    )
    return (
        props.backend,
        props.drawthings_endpoint,
        props.images_api_endpoint,
        props.model,
        props.prompt,
        props.negative_prompt,
        props.width,
        props.height,
        props.steps,
        props.cfg,
        props.sampler,
        props.seed,
        props.count,
        props.denoising,
        refs,
    )


def endpoint_of(snapshot):
    backend, drawthings_endpoint, images_api_endpoint = snapshot[0], snapshot[1], snapshot[2]
    return drawthings_endpoint if backend == "DRAWTHINGS" else images_api_endpoint


def _staging_dir():
    from . import runtime

    directory = runtime.paths().state_dir / "local-provider" / "local-image-staging"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _write_staged(directory, data):
    media_type = sniff_media_type(data)
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(media_type)
    if ext is None:
        raise OikodomeError(0, "Choose a PNG, JPEG or WebP reference image")
    name = f"ref-{uuid.uuid4().hex}.{ext}"
    (directory / name).write_bytes(data)
    return name


def _stage_reference(slot, context, directory):
    from . import capture

    if slot.source == "FILE":
        try:
            data = open(slot.path, "rb").read()
        except OSError:
            raise OikodomeError(0, "Reference image file not found") from None
        return _write_staged(directory, data)
    if slot.source in {"VIEWPORT", "CAMERA"}:
        if context is None:
            raise OikodomeError(
                0, "Capture needs the Blender window; run Generate from the sidebar"
            )
        tmp = directory / f"capture-{uuid.uuid4().hex}.png"
        capture.capture_still(context, str(tmp), source=slot.source)
        try:
            data = tmp.read_bytes()
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return _write_staged(directory, data)
    if slot.source == "SAVED":
        name = slot.staged_name
        if not name or not (directory / name).exists():
            raise OikodomeError(0, "The saved reference is no longer staged; choose it again")
        return name
    raise OikodomeError(0, "Choose a file, viewport, camera or saved reference")


def stage_references(props, context):
    """Copy every reference slot into the adapter staging dir.

    Returns the staged file names in slot order, for the estimate
    payload. Draw Things takes one reference image; the Images API
    takes up to sixteen.
    """
    directory = _staging_dir()
    staged = [_stage_reference(slot, context, directory) for slot in props.references]
    if props.backend == "DRAWTHINGS" and len(staged) > 1:
        raise OikodomeError(0, "Draw Things takes one reference image")
    if props.backend == "IMAGES_API" and len(staged) > 16:
        raise OikodomeError(0, "The Images API takes at most sixteen references")
    return staged


@dataclass
class ImageAction:
    identifier: str
    scene: object = field(repr=False)
    binding: tuple = field(repr=False)
    task: object = field(repr=False)
    phase: str = "QUOTING"
    quote: object = field(default=None, repr=False)
    request_id: str = ""
    cost: str = ""
    error: str = ""
    next_poll: float = 0.0
    started: float = 0.0
    assets: list = field(default_factory=list)
    read_index: int = 0
    results: list = field(default_factory=list)
    staged_names: list = field(default_factory=list)


class ImageJobs:
    """Own only presentation handles; the session owns workers and durable jobs."""

    def __init__(self, session, store, *, online=lambda: True):
        self.session, self.store, self._online = session, store, online

        self.actions = {}

    def current(self, scene):
        return next(
            (item for item in reversed(tuple(self.actions.values())) if item.scene == scene), None
        )

    def _allowed(self, endpoint):
        try:
            local = classify_endpoint(endpoint) == "local"
        except Exception:
            local = False
        return local or self._online()

    def _binding(self, item, scene):
        if (
            not self.session.active
            or item.scene != scene
            or scene not in tuple(bpy.data.scenes)
            or binding(scene) != item.binding
        ):
            raise OikodomeError(0, "The image inputs or scene changed; request a new price")
        return scene.oikodome_image

    def _reclaim_finished(self):
        for item in tuple(self.actions.values()):
            if item.task is not None or item.phase not in {"DONE", "ERROR"}:
                continue
            if item.request_id:
                record = self.store.get(item.request_id)
                if record is None or record.state not in {
                    JobState.SUCCEEDED,
                    JobState.FAILED,
                    JobState.CANCELED,
                    JobState.DOWNLOAD_FAILED,
                    JobState.READY,
                    JobState.APPLY_FAILED,
                    JobState.APPLIED,
                }:
                    continue
            self.actions.pop(item.identifier)
            return

    def quote(self, scene, context=None):
        current = self.current(scene)
        if current is not None and current.phase in BUSY:
            raise OikodomeError(0, "An image is already generating")
        if current is not None and current.request_id:
            record = self.store.get(current.request_id)
            if record is not None and record.state in {JobState.SUBMITTING, JobState.UNCERTAIN}:
                raise OikodomeError(0, "Inspect the uncertain saved image job before continuing")
        snapshot = binding(scene)
        backend, model = BACKEND_IDS[snapshot[0]], snapshot[3]
        prompt = snapshot[4]
        endpoint = endpoint_of(snapshot)
        if not prompt.strip():
            raise OikodomeError(0, "Describe the image to generate")
        if not self._allowed(endpoint):
            raise OikodomeError(
                0, "Allow Online Access is off; enable it in Preferences > System > Network"
            )
        props = scene.oikodome_image
        staged = stage_references(props, context)
        parameters = {
            "backend": backend,
            "baseUrl": endpoint,
            "model": model,
            "prompt": prompt,
            "negativePrompt": snapshot[5],
            "width": snapshot[6],
            "height": snapshot[7],
            "steps": snapshot[8],
            "cfg": snapshot[9],
            "sampler": snapshot[10],
            "seed": snapshot[11],
            "count": snapshot[12],
            "denoisingStrength": snapshot[13],
            "initImages": staged,
            "mask": None,
        }
        if current is not None:
            self.actions.pop(current.identifier)
        if len(self.actions) >= 32:
            self._reclaim_finished()
        if len(self.actions) >= 32:
            raise OikodomeError(0, "Finish an existing image action first")
        if scene == bpy.context.scene:
            bpy.context.view_layer.update()
        origin = self.session.capture(scene)
        task = self.session.quote_image(parameters, origin=origin)
        item = ImageAction(uuid.uuid4().hex, scene, snapshot, task)
        item.started = time.monotonic()
        item.staged_names = staged
        self.actions[item.identifier] = item
        return item

    def approve(self, identifier, scene, *, approved_cost):
        item = self.actions.get(identifier)
        if item is None or item.phase != "READY" or item.quote is None:
            raise OikodomeError(
                0, "Use a fresh image quote; inspect existing jobs before continuing"
            )
        self._binding(item, scene)
        if approved_cost != item.cost or not self._allowed(endpoint_of(item.binding)):
            raise OikodomeError(0, "Approve the unchanged exact price while online")
        item.phase, item.error = "ERROR", "Submission needs review; inspect saved jobs"
        prepared = self.session.prepare_quote(item.quote)
        item.request_id = prepared.intent.request_id
        estimate = item.quote.estimate
        item.task = self.session.submit(
            prepared,
            operation=estimate.operation,
            target_id=estimate.target_id,
            payload=estimate.payload,
        )
        item.phase, item.error = "SUBMITTING", ""
        item.started = time.monotonic()
        return item

    def cancel(self, scene):
        """Stop waiting for the current job; cannot unsend a sent request."""
        item = self.current(scene)
        if item is None or item.phase not in BUSY:
            raise OikodomeError(0, "No image job is running")
        item.phase, item.error = "ERROR", USER_CANCELED
        item.task = None
        return item

    def _completion(self, item):
        completions = self.session.drain(task=item.task)
        if not completions:
            raise OikodomeError(0, "Image command completion is unavailable")
        if completions[0].error is not None:
            raise completions[0].error
        return completions[0]

    def _save_result(self, item, result):
        if result.record.intent.request_id != item.request_id:
            raise OikodomeError(0, "The returned image does not match this action")
        if result.asset_id not in {asset_id for asset_id, _ in item.assets}:
            raise OikodomeError(0, "The returned image is not one of this job's results")
        from . import runtime

        path = image_apply.save_result_bytes(
            runtime.paths().state_dir,
            item.request_id,
            item.read_index,
            result.media_type,
            result.data,
        )
        item.results.append(
            {"asset_id": result.asset_id, "media_type": result.media_type, "path": str(path)}
        )
        item.read_index += 1

    def poll(self):
        if not self.session.active:
            return
        for item in tuple(self.actions.values()):
            if item.phase not in BUSY:
                continue
            try:
                if item.task is not None:
                    if not item.task.done():
                        continue
                    completion = self._completion(item)
                    item.task = None
                    if item.phase == "QUOTING":
                        self._binding(item, item.scene)
                        item.quote = self.session.deliver(completion, lambda value, *_: value)
                        item.cost, item.phase = str(item.quote.estimate.cost), "READY"
                        continue
                    if item.phase == "READING":
                        self.session.deliver(
                            completion,
                            lambda result, scene, target, item=item: self._save_result(
                                item, result
                            ),
                        )
                        if item.read_index >= len(item.assets):
                            item.phase = "DONE"
                        else:
                            asset_id, _ = item.assets[item.read_index]
                            record = self.store.get(item.request_id)
                            item.task = self.session.read_image_bytes(
                                item.request_id,
                                expected_revision=record.revision,
                                asset_id=asset_id,
                            )
                        continue
                    if item.phase == "LISTING":
                        record = completion.result
                        assets = [
                            (entry.asset.asset_id, entry.asset.media_type)
                            for entry in record.results
                        ]
                        if not assets or any(
                            not media_type.startswith("image/") for _, media_type in assets
                        ):
                            raise OikodomeError(0, "The image job returned no usable images")
                        item.assets = assets
                        item.read_index = 0
                        asset_id, _ = assets[0]
                        item.task = self.session.read_image_bytes(
                            item.request_id,
                            expected_revision=record.revision,
                            asset_id=asset_id,
                        )
                        item.phase = "READING"
                        continue
                    if item.phase == "POLLING":
                        item.next_poll = time.monotonic() + 2
                record = self.store.get(item.request_id)
                if record is None:
                    raise OikodomeError(0, "The saved image job is unavailable")
                if record.state == JobState.REMOTE:
                    item.phase = "POLLING"
                    if time.monotonic() >= item.next_poll and self._allowed(
                        endpoint_of(item.binding)
                    ):
                        item.task = self.session.refresh_remote(
                            item.request_id, expected_revision=record.revision, automatic=True
                        )
                elif record.state == JobState.SUCCEEDED:
                    if self._allowed(endpoint_of(item.binding)):
                        item.phase = "LISTING"
                        item.task = self.session.load_results(
                            item.request_id, expected_revision=record.revision
                        )
                else:
                    if record.state == JobState.FAILED:
                        # A failed record names its own cause when the
                        # refresh captured one; only then is the log the
                        # next place to look.
                        cause = getattr(record, "error", None)
                        if cause:
                            raise OikodomeError(0, cause)
                        raise OikodomeError(
                            0,
                            "Failed on the endpoint; open the Oikodome log from Jobs for the cause",
                        )
                    raise OikodomeError(
                        0, "Inspect the saved image job; do not repeat an uncertain submission"
                    )
            except Exception as error:
                stage = item.phase
                item.task, item.phase = None, "ERROR"
                if not item.request_id:
                    item.error = (
                        str(error)
                        if isinstance(error, (DuplicateRequestError, OikodomeError))
                        else "Image price unavailable or inputs changed; request a new price"
                    )
                elif self._stopped(item.request_id) == CANCELED:
                    item.error = CANCELED
                elif isinstance(error, ValueError):
                    item.error = "Image reply could not be read; see the Oikodome log"
                elif isinstance(error, (DuplicateRequestError, OikodomeError)):
                    item.error = str(error)
                else:
                    item.error = "Image generation stopped; see the Oikodome log"
                _log_failure(stage, item.request_id, error)

    def _stopped(self, request_id):
        try:
            record = self.store.get(request_id)
        except Exception:
            record = None
        if record is not None and record.state == JobState.CANCELED and not record.remote_job_id:
            return CANCELED
        return "Image stopped; inspect the saved job"
