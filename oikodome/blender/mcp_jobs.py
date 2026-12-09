# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP job driver: quote, approve and completion over the shared session.

The panel drivers (blockout_jobs, prompt_jobs) bind a quote to scene
properties the user edits. An MCP agent has no panel: it passes the text
and options as tool arguments. This driver mirrors those state machines
over the same application-owned JobSession and JobStore, keyed by the
arguments instead of the props, and persists completions through the
coordinator's persist_completion command so a finished job's outcome is
in the store even when no panel is open and no UI driver is polling.
"""

import uuid
from dataclasses import dataclass, field

import bpy

from ..core.api.errors import OikodomeError
from ..core.jobs.store import JobState
from ..core.scene import blockout
from . import file_state
from .blockout_jobs import MODEL

BLOCKOUT_ACTIONS = {"DESIGN", "REFINE"}
PROMPT_ACTIONS = {"GENERATE", "REWRITE", "TRANSLATE"}
PROMPT_MODES = {"GENERATE": "structured", "REWRITE": "completion"}
BUSY = {"QUOTING", "SUBMITTING", "PERSISTING", "READING"}
MAX_ACTIONS = 64


@dataclass
class McpAction:
    identifier: str
    kind: str  # "blockout" or "prompt"
    action: str
    scene: object = field(repr=False)
    binding: tuple = field(repr=False)
    task: object = field(default=None, repr=False)
    phase: str = "QUOTING"
    quote: object = field(default=None, repr=False)
    request_id: str = ""
    cost: str = ""
    error: str = ""
    prompts: tuple = ()
    applied: bool = False


class McpJobs:
    """Own only MCP presentation handles; the session owns workers and jobs."""

    def __init__(self, session, store, *, online=lambda: True):
        self.session, self.store, self._online = session, store, online
        self.actions = {}

    # -- quotes ---------------------------------------------------------

    def quote_blockout(self, scene, action, text=None, scene_type=None, scale=None, thinking=False):
        if action not in BLOCKOUT_ACTIONS:
            raise OikodomeError(0, "Choose Design or Refine")
        self._check_capacity()
        props = scene.oikodome_blockout
        if text is None:
            text = props.prompt if action == "DESIGN" else props.refine
        scene_type = props.scene_type if scene_type is None else scene_type
        scale = props.scale if scale is None else scale
        if not isinstance(text, str) or not text.strip():
            raise OikodomeError(0, "Write the requested plan or refinement first")
        if scene_type not in {key for key, *_ in blockout.SCENE_TYPES}:
            raise OikodomeError(0, "Choose a supported scene type")
        if scale not in {key for key, *_ in blockout.SCALES}:
            raise OikodomeError(0, "Choose a supported scale")
        if not self._online():
            raise OikodomeError(0, "Online access is disabled for this endpoint")
        previous = None
        if action == "REFINE":
            try:
                previous = blockout.parse_complete_plan(props.plan_json)
            except (ValueError, RecursionError):
                raise OikodomeError(
                    0, "Design or apply a complete Blockout plan before refining it"
                ) from None
        instruction = blockout.instruction(text, scene_type, scale, previous=previous)
        parameters = {"instruction": instruction, "numOutputs": 1}
        if thinking:
            parameters["thinkingLevel"] = "low"
        binding = (action, text, scene_type, scale, bool(thinking), props.plan_json)
        return self._quote(scene, "blockout", action, binding, parameters)

    def quote_prompt(self, scene, action, text=None):
        if action not in PROMPT_ACTIONS:
            raise OikodomeError(0, "Choose a supported prompt action")
        self._check_capacity()
        lane = scene.oikodome.lane_state("image")
        if lane is None:
            raise OikodomeError(0, "The prompt field is unavailable")
        original = lane.prompt if text is None else text
        if action in {"REWRITE", "TRANSLATE"} and not original.strip():
            raise OikodomeError(0, "Write a prompt first")
        if not self._online():
            raise OikodomeError(0, "Online access is disabled for this endpoint")
        if scene == bpy.context.scene:
            bpy.context.view_layer.update()
        origin = self.session.capture(scene)
        if action == "TRANSLATE":
            task = self.session.quote_translate({"prompt": original}, origin=origin)
        else:
            parameters = {"mode": PROMPT_MODES[action], "numResults": 1}
            if original.strip():
                parameters["prompt"] = original
            task = self.session.quote_prompt(parameters, origin=origin)
        item = McpAction(uuid.uuid4().hex, "prompt", action, scene, (action, original), task=task)
        self.actions[item.identifier] = item
        return item

    def _quote(self, scene, kind, action, binding, parameters):
        if scene == bpy.context.scene:
            bpy.context.view_layer.update()
        origin = self.session.capture(scene)
        task = self.session.quote_model(MODEL, parameters, origin=origin)
        item = McpAction(uuid.uuid4().hex, kind, action, scene, binding, task=task)
        self.actions[item.identifier] = item
        return item

    def _retire_expired_quotes(self):
        """Drop READY quotes the session can no longer prepare.

        An abandoned estimate stays READY forever: the poll loop skips
        it and only terminal entries are evicted, so without this the
        registry fills and no new estimate is possible. Approval already
        refuses a retired quote, because it is no longer in the registry.
        """
        for key in [
            key
            for key, item in self.actions.items()
            if item.phase == "READY" and self.session.quote_expired(item.quote)
        ]:
            self.actions.pop(key)

    def _check_capacity(self):
        if len(self.actions) >= MAX_ACTIONS:
            self._retire_expired_quotes()
            for key in [k for k, item in self.actions.items() if item.phase in {"DONE", "ERROR"}]:
                self.actions.pop(key)
        if len(self.actions) >= MAX_ACTIONS:
            raise OikodomeError(0, "Finish an existing MCP job action first")

    def discard(self, identifier):
        """Drop one unsubmitted READY quote; active or uncertain work is never discarded."""
        item = self.actions.get(identifier)
        if item is None:
            raise OikodomeError(0, "Use a fresh MCP quote; inspect existing jobs before continuing")
        if item.phase != "READY":
            raise OikodomeError(0, "Only an unsubmitted quote can be discarded")
        self.actions.pop(identifier)
        return item

    # -- approval ---------------------------------------------------------

    def approve(self, identifier, *, approved_cost, expected_kind):
        item = self.actions.get(identifier)
        if item is None or item.phase != "READY" or item.quote is None:
            raise OikodomeError(0, "Use a fresh MCP quote; inspect existing jobs before continuing")
        if item.kind != expected_kind:
            raise OikodomeError(
                0, f"Quote {identifier} is for a {item.kind} request, not a {expected_kind} request"
            )
        self._binding(item)
        if approved_cost != item.cost or not self._online():
            raise OikodomeError(0, "Approve the unchanged exact cost while online")
        # Consume the approval before any possibly uncertain persistence.
        item.phase, item.error = "ERROR", "Submission needs review; inspect the saved job"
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
        return item

    def _binding(self, item):
        # MCP inputs freeze into the estimate payload at quote time (the
        # coordinator rechecks the payload and the captured origin at
        # submit), so unlike the panel drivers there are no live props to
        # rebind: only the session and the scene must still be the quoted
        # ones. Prompt application re-checks its field at delivery time.
        if not self.session.active or item.scene not in tuple(bpy.data.scenes):
            raise OikodomeError(0, "The job context changed; request a new quote")

    # -- polling ------------------------------------------------------------

    def poll(self):
        if not self.session.active:
            return
        for item in tuple(self.actions.values()):
            if item.phase not in BUSY or item.task is None:
                continue
            if not item.task.done():
                continue
            task, item.task = item.task, None
            try:
                outcomes = self.session.drain(task=task)
                if not outcomes:
                    raise OikodomeError(0, "The job command completion is unavailable")
                if outcomes[0].error is not None:
                    raise outcomes[0].error
                completion = outcomes[0]
                if item.phase == "QUOTING":
                    item.quote = self.session.deliver(completion, lambda value, *_: value)
                    item.cost = str(item.quote.estimate.cost)
                    item.phase = "READY"
                elif item.phase == "SUBMITTING":
                    record = self.store.get(item.request_id)
                    if record is None:
                        raise OikodomeError(0, "The saved job is unavailable")
                    item.task = self.session.persist_completion(
                        item.request_id, expected_revision=record.revision
                    )
                    item.phase = "PERSISTING"
                elif item.phase == "PERSISTING":
                    record = completion.result
                    if record.state == JobState.SUCCEEDED and item.kind == "prompt":
                        item.task = self.session.read_prompt_results(
                            item.request_id, expected_revision=record.revision
                        )
                        item.phase = "READING"
                    else:
                        item.phase = "DONE"
                        if record.state != JobState.SUCCEEDED:
                            item.error = "The job did not succeed; inspect the saved job"
                elif item.phase == "READING":
                    result = completion.result
                    if result.record.intent.request_id != item.request_id:
                        raise OikodomeError(0, "The returned prompt does not match this action")
                    item.prompts = tuple(result.prompts)
                    self._apply_prompt(item)
                    item.phase = "DONE"
            except Exception as error:
                item.task, item.phase = None, "ERROR"
                item.error = str(error) or "The job action stopped; inspect the saved job"

    def _apply_prompt(self, item):
        """Panel parity: the result lands in the field it was quoted from,
        only when that field still holds the quoted text."""
        if len(item.prompts) != 1:
            return
        lane = item.scene.oikodome.lane_state("image")
        if lane is None or lane.prompt != item.binding[1]:
            return
        lane.prompt = item.prompts[0]
        item.applied = True
        file_state.mark_modified("Oikodome prompt")

    # -- store-first status ---------------------------------------------------

    def record(self, request_id):
        return self.store.get(request_id)

    def persist_task(self, request_id):
        """A persist_completion task for a still-REMOTE record, else None."""
        record = self.store.get(request_id)
        if record is None or record.state not in {JobState.REMOTE, JobState.CANCEL_REQUESTED}:
            return None
        return self.session.persist_completion(request_id, expected_revision=record.revision)

    def read_prompt_task(self, request_id):
        record = self.store.get(request_id)
        if record is None or record.state != JobState.SUCCEEDED:
            return None
        if record.intent.operation not in {"prompt", "translate"}:
            return None
        return self.session.read_prompt_results(request_id, expected_revision=record.revision)
