# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP tools for the local endpoint's jobs: Blockout and Prompt Spark.

Every job runs on the AI endpoint the user configured (a local server
or their own API key); there is no other provider. Work follows the
engine's two-step shape: an estimate tool quotes the exact request at
an exact cost (always "0" on a local endpoint, but the binding still
proves the approved quote is the submitted one), and an approve tool
submits it once. Handlers run on Blender's main thread; the waiting
happens in DeferredTool steps on the HTTP thread.
"""

import bpy

from ..blender import file_state, runtime
from ..core.api.errors import OikodomeError
from .protocol import DeferredTool, ToolSpec

_BUSY = {"QUOTING", "SUBMITTING", "PERSISTING", "READING"}


def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


def _finish_item(jobs, item, done):
    """A DeferredTool finish that advances the item one step per round.

    Each round polls the driver on the main thread; while the item is
    still busy with a new worker task, hand that task back as the next
    DeferredTool so the wait stays on the HTTP thread.
    """

    def finish(_):
        if runtime.ensure_mcp_jobs() is not jobs:
            raise OikodomeError(0, "The job context changed; quote again")
        jobs.poll()
        if item.phase in _BUSY and item.task is not None:
            return DeferredTool(item.task.result, finish)
        return done(item)

    return finish


def _quote_done(kind):
    def done(item):
        if item.phase != "READY":
            raise OikodomeError(0, item.error or f"The {kind} quote is unavailable")
        return {"quote_id": item.identifier, "action": item.action, "cost_exact": item.cost}

    return done


def estimate_blockout(args):
    jobs = runtime.ensure_mcp_jobs()
    item = jobs.quote_blockout(
        bpy.context.scene,
        args["action"],
        text=args.get("prompt"),
        scene_type=args.get("scene_type"),
        scale=args.get("scale"),
        thinking=bool(args.get("thinking", False)),
    )
    return DeferredTool(item.task.result, _finish_item(jobs, item, _quote_done("Blockout")))


def estimate_prompt(args):
    jobs = runtime.ensure_mcp_jobs()
    item = jobs.quote_prompt(bpy.context.scene, args["action"], text=args.get("prompt"))
    return DeferredTool(item.task.result, _finish_item(jobs, item, _quote_done("prompt")))


def _approve_done(item):
    if item.phase == "ERROR":
        raise OikodomeError(0, item.error or "The job stopped; inspect the saved job")
    if item.error:
        return {"request_id": item.request_id, "state": "failed", "error": item.error}
    result = {"request_id": item.request_id, "state": "succeeded"}
    if item.kind == "prompt":
        result["prompts"] = list(item.prompts)
        result["applied"] = item.applied
    return result


def approve_blockout(args):
    jobs = runtime.ensure_mcp_jobs()
    item = jobs.approve(
        args["quote_id"], approved_cost=args["approved_cost"], expected_kind="blockout"
    )
    return DeferredTool(item.task.result, _finish_item(jobs, item, _approve_done))


def approve_prompt(args):
    jobs = runtime.ensure_mcp_jobs()
    item = jobs.approve(
        args["quote_id"], approved_cost=args["approved_cost"], expected_kind="prompt"
    )
    return DeferredTool(item.task.result, _finish_item(jobs, item, _approve_done))


def discard_quote(args):
    jobs = runtime.ensure_mcp_jobs()
    item = jobs.discard(args["quote_id"])
    return {"quote_id": item.identifier, "state": "discarded"}


def list_local_jobs(args):
    context_id, items = runtime.local_job_recovery()
    return {
        "context_id": context_id,
        "jobs": [
            {
                "request_id": item.record.intent.request_id,
                "revision": item.record.revision,
                "state": item.record.state.value,
                "action": item.action.value,
                "operation": item.record.intent.operation,
                "target_id": item.record.intent.target_id,
                "cost_exact": item.record.intent.quote_cost,
                "source": getattr(item.record.intent, "source", "generation"),
                "remote_job_id": item.record.remote_job_id,
            }
            for item in items
        ],
    }


def _status_report(record, prompts=None):
    report = {
        "request_id": record.intent.request_id,
        "revision": record.revision,
        "state": record.state.value,
        "operation": record.intent.operation,
        "target_id": record.intent.target_id,
        "cost_exact": record.intent.quote_cost,
        "remote_job_id": record.remote_job_id,
        "results": len(record.results),
    }
    if prompts is not None:
        report["prompts"] = list(prompts)
    return report


def job_status(args):
    jobs = runtime.ensure_mcp_jobs()
    request_id = args["request_id"]
    if jobs.record(request_id) is None:
        raise OikodomeError(0, "The job is not in this endpoint's saved jobs; use list_local_jobs")

    def read_prompts(record):
        task = jobs.read_prompt_task(request_id)
        if task is None:
            return _status_report(record)

        def finish_read(_):
            outcomes = jobs.session.drain(task=task)
            if not outcomes or outcomes[0].error is not None:
                return _status_report(jobs.record(request_id))
            return _status_report(outcomes[0].result.record, outcomes[0].result.prompts)

        return DeferredTool(task.result, finish_read)

    task = jobs.persist_task(request_id)
    if task is None:
        return read_prompts(jobs.record(request_id))

    def finish_persist(_):
        outcomes = jobs.session.drain(task=task)
        if not outcomes:
            raise OikodomeError(0, "The job completion could not be persisted")
        if outcomes[0].error is not None:
            raise outcomes[0].error
        return read_prompts(outcomes[0].result)

    return DeferredTool(task.result, finish_persist)


def prepare_blockout_plan(args):
    recovery = runtime.blockout_recovery(args["context_id"])
    review = recovery.prepare(args["request_id"], args["expected_revision"], bpy.context.scene)
    return recovery.status(review.identifier)


def blockout_plan_status(args):
    recovery = runtime.blockout_recovery(args["context_id"])
    recovery.poll()
    if args.get("discard", False):
        review = recovery.reviews.get(args["review_id"])
        if review is not None and review.task is not None:
            raise OikodomeError(0, "Wait for the saved-plan read before discarding its review")
        recovery.discard(args["review_id"])
        return {"state": "discarded"}
    return recovery.status(args["review_id"])


def apply_blockout_plan(args):
    result = runtime.blockout_recovery(args["context_id"]).apply(args["review_id"])
    # The native Use saved plan operator declares Undo; an agent's approval is marked here.
    file_state.mark_modified("Oikodome Blockout plan")
    return result


SPECS = (
    ToolSpec(
        "estimate_blockout",
        (
            "Quote one Blockout plan (a greybox scene layout) on the configured endpoint. Nothing is submitted.\n"
            "Args:\n"
            "  - action: required string, DESIGN for a new plan or REFINE to revise the scene's stored plan.\n"
            "  - prompt: optional string, the design or refinement text; defaults to the Blockout panel's text for the action.\n"
            "  - scene_type: optional string, one of exterior, interior, level, nature, architecture (default the panel's).\n"
            "  - scale: optional string, one of human, room, building, district (default the panel's).\n"
            "  - thinking: optional boolean; true lets the model reason before answering (default false).\n"
            'Returns: quote_id, action and cost_exact (always "0" on the configured endpoint). Show the request and the cost to the user; approve_blockout needs their explicit approval and this exact cost, within about two minutes before the quote expires.\n'
            'Example: {"action": "DESIGN", "prompt": "a walled courtyard with a well"}.\n'
            "Local only: the plan is written by the configured endpoint; no other service is contacted."
        ),
        _schema(
            {
                "action": {"type": "string", "enum": ["DESIGN", "REFINE"]},
                "prompt": {"type": "string"},
                "scene_type": {
                    "type": "string",
                    "enum": ["exterior", "interior", "level", "nature", "architecture"],
                },
                "scale": {"type": "string", "enum": ["human", "room", "building", "district"]},
                "thinking": {"type": "boolean"},
            },
            ["action"],
        ),
        estimate_blockout,
    ),
    ToolSpec(
        "approve_blockout",
        (
            "Submit the quoted Blockout plan once, at the exact cost the user approved. Call only after the user explicitly approves the estimate_blockout request and its cost.\n"
            "Args:\n"
            "  - quote_id: required string, from estimate_blockout.\n"
            "  - approved_cost: required string, the exact cost_exact the user approved.\n"
            "Returns: request_id and state (succeeded, or failed with an error note). The plan text is saved with the job; no geometry is built. Read it with prepare_blockout_plan, then apply_blockout_plan after the user approves the destination. Never repeat an uncertain submission; inspect job_status instead.\n"
            'Example: {"quote_id": "saved-quote", "approved_cost": "0"}.\n'
            "Local only: one submission to the configured endpoint."
        ),
        _schema(
            {"quote_id": {"type": "string"}, "approved_cost": {"type": "string"}},
            ["quote_id", "approved_cost"],
        ),
        approve_blockout,
    ),
    ToolSpec(
        "estimate_prompt",
        (
            "Quote one Prompt Spark rewrite on the configured endpoint: write a new prompt, rewrite one, or translate one to English. Nothing is submitted.\n"
            "Args:\n"
            "  - action: required string, GENERATE, REWRITE or TRANSLATE.\n"
            "  - prompt: optional string, the source text; defaults to the current prompt field. REWRITE and TRANSLATE need a nonempty text.\n"
            'Returns: quote_id, action and cost_exact (always "0" on the configured endpoint). Show the request and the cost to the user; approve_prompt needs their explicit approval and this exact cost, within about two minutes before the quote expires.\n'
            'Example: {"action": "REWRITE", "prompt": "a castle on a hill"}.\n'
            "Local only: the text is written by the configured endpoint."
        ),
        _schema(
            {
                "action": {"type": "string", "enum": ["GENERATE", "REWRITE", "TRANSLATE"]},
                "prompt": {"type": "string"},
            },
            ["action"],
        ),
        estimate_prompt,
    ),
    ToolSpec(
        "approve_prompt",
        (
            "Submit the quoted Prompt Spark request once, at the exact cost the user approved. Call only after the user explicitly approves the estimate_prompt request and its cost.\n"
            "Args:\n"
            "  - quote_id: required string, from estimate_prompt.\n"
            "  - approved_cost: required string, the exact cost_exact the user approved.\n"
            "Returns: request_id, state, prompts (the resulting texts) and applied: true when the result also replaced the prompt field it was quoted from (only while that field still holds the quoted text). Never repeat an uncertain submission; inspect job_status instead.\n"
            'Example: {"quote_id": "saved-quote", "approved_cost": "0"}.\n'
            "Local only: one submission to the configured endpoint."
        ),
        _schema(
            {"quote_id": {"type": "string"}, "approved_cost": {"type": "string"}},
            ["quote_id", "approved_cost"],
        ),
        approve_prompt,
    ),
    ToolSpec(
        "discard_quote",
        (
            "Drop one unsubmitted quote from estimate_blockout or estimate_prompt, freeing its place.\n"
            "Args:\n"
            "  - quote_id: required string, from an estimate tool.\n"
            "Returns: quote_id and state discarded. The quote can no longer be approved. Only a READY quote can be discarded; an active submission is never discarded.\n"
            "Local only."
        ),
        _schema({"quote_id": {"type": "string"}}, ["quote_id"]),
        discard_quote,
    ),
    ToolSpec(
        "list_local_jobs",
        (
            "List this endpoint's saved jobs in the current context, newest context first, without running anything.\n"
            "Args: none.\n"
            "Returns: context_id and jobs[] with request_id, revision, state, action (what recovery allows), operation, target_id, cost_exact, source and remote_job_id. Use a request_id and revision from here with job_status or prepare_blockout_plan.\n"
            "Example: {}.\n"
            "Local only: reads the local job store."
        ),
        _schema({}),
        list_local_jobs,
        {"readOnlyHint": True},
    ),
    ToolSpec(
        "job_status",
        (
            "Read one saved job's state, persisting its completion first when it already finished on the endpoint.\n"
            "Args:\n"
            "  - request_id: required string, from an approve tool or list_local_jobs.\n"
            "Returns: request_id, revision, state, operation, target_id, cost_exact, remote_job_id and results (count). Prompt and translate jobs also return their prompts once succeeded. A Blockout plan's text is read through prepare_blockout_plan, not here.\n"
            'Example: {"request_id": "saved-request"}.\n'
            "Local only: reads the local job store and, when needed, the endpoint's saved job record."
        ),
        _schema({"request_id": {"type": "string"}}, ["request_id"]),
        job_status,
        {"readOnlyHint": True},
    ),
    ToolSpec(
        "prepare_blockout_plan",
        (
            "Read and validate one saved Blockout plan for the current scene, without generating or building geometry.\n"
            "Args:\n"
            "  - context_id: required string, from list_local_jobs.\n"
            "  - request_id: required string, the saved Blockout job.\n"
            "  - expected_revision: required integer, the job's revision from list_local_jobs.\n"
            "Returns: review_id, state, scene, elements, groups, replaces_plan and error. Poll blockout_plan_status until state is ready, then review the destination and replacement with the user before apply_blockout_plan.\n"
            'Example: {"context_id": "current-context", "request_id": "saved-request", "expected_revision": 3}.\n'
            "Local only: reads the saved plan text from the local job store."
        ),
        _schema(
            {
                "context_id": {"type": "string"},
                "request_id": {"type": "string"},
                "expected_revision": {"type": "integer", "minimum": 0},
            },
            ["context_id", "request_id", "expected_revision"],
        ),
        prepare_blockout_plan,
    ),
    ToolSpec(
        "blockout_plan_status",
        (
            "Poll one saved-plan review from prepare_blockout_plan, or discard it.\n"
            "Args:\n"
            "  - context_id: required string, from list_local_jobs.\n"
            "  - review_id: required string, from prepare_blockout_plan.\n"
            "  - discard: optional boolean; true drops the review once its read has finished.\n"
            "Returns: review_id, state (listing, reading, ready, error or discarded), scene, elements, groups, replaces_plan and error.\n"
            'Example: {"context_id": "current-context", "review_id": "saved-review"}.\n'
            "Local only."
        ),
        _schema(
            {
                "context_id": {"type": "string"},
                "review_id": {"type": "string"},
                "discard": {"type": "boolean"},
            },
            ["context_id", "review_id"],
        ),
        blockout_plan_status,
        {"readOnlyHint": True},
    ),
    ToolSpec(
        "apply_blockout_plan",
        (
            "Apply a ready saved-plan review to its destination scene, once, after the user explicitly approves the destination and the plan it replaces. It never spends and never builds geometry.\n"
            "Args:\n"
            "  - context_id: required string, from list_local_jobs.\n"
            "  - review_id: required string, a ready review from prepare_blockout_plan.\n"
            "Returns: scene, elements and geometry_changed=false. The scene's stored Blockout plan is replaced; building geometry stays the native Build plan action in the Blockout panel.\n"
            'Example: {"context_id": "current-context", "review_id": "saved-review"}.\n'
            "Local only."
        ),
        _schema(
            {"context_id": {"type": "string"}, "review_id": {"type": "string"}},
            ["context_id", "review_id"],
        ),
        apply_blockout_plan,
    ),
)
