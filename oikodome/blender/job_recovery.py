# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit shared-job recovery controls; drawing never changes stored jobs."""

import logging
from datetime import datetime

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty

from ..core.api.errors import OikodomeError
from ..core.jobs.playback import PLAYBACK_TYPES
from ..core.jobs.records import JobRecord
from ..core.jobs.store import JobState
from ..core.ui import saved_job_actions
from . import result_media, review_previews, runtime

# Saved media types playback accepts; describe() owns no media policy.
RESULT_TYPES = saved_job_actions.ResultTypes(
    playback={media_type: value[0] for media_type, value in PLAYBACK_TYPES.items()},
)


class OIKODOME_OT_inspect_saved_jobs(bpy.types.Operator):
    bl_idname = "oikodome.inspect_saved_jobs"
    bl_label = "Inspect saved jobs"
    bl_description = "Show this connection's saved jobs without resubmitting or applying results"

    def execute(self, context):
        try:
            # Local jobs only. The durable store holds StoredJob rows
            # (intent/state/results), but the Jobs panel draws JobRecord
            # rows (local_id/meta/status/error), so convert before
            # merging: passing StoredJob rows straight into the views
            # crashes on the missing local_id attribute.
            store = runtime.ensure_job_store()
            model_id = runtime.local_config().model
            stored = store.records()
            if not stored:
                self.report({"INFO"}, "No saved jobs found")
                return {"FINISHED"}
            views = tuple(stored_job_to_view(row, model_id) for row in stored)
            runtime.show_job_views(views)
            needing = [view for view in views if view.error is not None]
            summary = f"{len(views)} saved jobs; {len(needing)} need review"
            if needing:
                named = ", ".join(f"{view.lane} {view.status}" for view in needing[:3])
                summary += f": {named}"
            self.report({"INFO"}, summary)
        except Exception as error:
            logging.getLogger(__name__).exception("Inspect saved jobs failed")
            self.report({"ERROR"}, f"Could not inspect saved jobs: {error}")
            return {"CANCELLED"}
        return {"FINISHED"}


def stored_job_to_view(stored, model_id):
    """Convert one durable StoredJob into the JobRecord the panel draws.

    The store keeps no prompt text and no failure text, so a view shows
    the configured model and, for uncertain or failed rows, an honest
    review note instead of an invented cause.
    """
    operation = stored.intent.operation
    lane = {"prompt": "image", "translate": "image", "model": "blockout"}.get(operation, operation)
    state = stored.state
    if state in {JobState.SUCCEEDED, JobState.READY, JobState.APPLIED}:
        status = "succeeded"
    elif state == JobState.FAILED:
        status = "failed"
    elif state == JobState.CANCELED:
        status = "canceled"
    else:
        status = state.value
    if state in {JobState.UNCERTAIN, JobState.SUBMITTING}:
        error = "Submission needs review; the outcome is uncertain"
    elif state == JobState.FAILED:
        # A stored provider cause names the failure; without one the log
        # stays the only place that can carry it.
        error = getattr(stored, "error", None) or (
            "Failed on the endpoint; open the Oikodome log from Jobs for the cause"
        )
    else:
        error = None
    created_at = 0.0
    if stored.claimed_at:
        try:
            created_at = datetime.fromisoformat(
                stored.claimed_at.replace("Z", "+00:00")
            ).timestamp()
        except ValueError:
            created_at = 0.0
    return JobRecord(
        local_id=stored.intent.request_id,
        lane=lane,
        kind=operation,
        model_id=model_id,
        body={},
        status=status,
        error=error,
        created_at=created_at,
        updated_at=created_at,
        meta={"model_name": model_id, "stored_state": state.value},
    )


def cancel_prepared_message(request_id):
    """Describe a local discard; reading the saved intent never changes it."""
    message = "Cancel this unsent request locally; nothing is sent to Oikodome."
    store = runtime.state.job_store
    try:
        record = store.get(request_id) if store is not None else None
    except Exception:
        record = None
    if record is not None and record.intent.film_task is not None:
        # A canceled record still reserves its Film task identity.
        message += " A Film task stays reserved; use a new take name to try again."
    return message


# Shown before marking an unconfirmed request reviewed for this session.
REVIEW_MESSAGE = (
    "Oikodome may have started this request. Check your Oikodome history first: "
    "an identical request sent now could be charged twice."
)


class OIKODOME_OT_open_log(bpy.types.Operator):
    bl_idname = "oikodome.open_log"
    bl_label = "Open Oikodome log"
    bl_description = (
        "Reveal the local Oikodome log file, which records job failures with their cause"
    )

    def execute(self, context):
        try:
            # Never wm.path_open: it hands the opener Blender's whole
            # environment, which can hold Oikodome credentials. The
            # playback launcher runs credential-free instead.
            from ..core.jobs.playback import system_open

            path = runtime.oikodome_log_path()
            if not path.exists():
                path.touch(exist_ok=True)
            system_open(str(path))
        except Exception as error:
            logging.getLogger(__name__).exception("Open Oikodome log failed")
            self.report({"ERROR"}, f"Could not open the Oikodome log: {error}")
            return {"CANCELLED"}
        return {"FINISHED"}


class OIKODOME_OT_recover_job(bpy.types.Operator):
    bl_idname = "oikodome.recover_job"
    bl_label = "Recover saved job"
    bl_description = "Perform the selected recovery action without submitting a new generation"

    context_id: StringProperty(options={"HIDDEN"})
    request_id: StringProperty(options={"HIDDEN"})
    expected_revision: IntProperty(min=0, options={"HIDDEN"})
    action: EnumProperty(
        items=[
            (key, saved_job_actions.LABELS[key], saved_job_actions.LABELS[key])
            for key in saved_job_actions.RECOVERY_ACTIONS
        ]
    )

    def invoke(self, context, event):
        if self.action == "cancel_prepared":
            return context.window_manager.invoke_confirm(
                self,
                event,
                title="Cancel prepared job?",
                message=cancel_prepared_message(self.request_id),
                confirm_text="Discard unsent job",
            )
        if self.action == "cancel":
            return context.window_manager.invoke_confirm(self, event)
        if self.action == "mark_reviewed":
            return context.window_manager.invoke_confirm(
                self,
                event,
                title="Mark unconfirmed request reviewed?",
                message=REVIEW_MESSAGE,
                confirm_text="Mark reviewed",
            )
        return self.execute(context)

    def execute(self, context):
        try:
            if self.action == "cancel_prepared":
                # The same revision- and context-guarded command as MCP cancel_prepared_job.
                runtime.cancel_prepared_job(
                    self.context_id, self.request_id, self.expected_revision
                )
            else:
                runtime.control_model_job(
                    self.context_id, self.request_id, self.expected_revision, self.action
                )
        except OikodomeError as error:
            self.report({"ERROR"}, error.reason)
            return {"CANCELLED"}
        except Exception:
            self.report({"ERROR"}, "Recovery did not complete; inspect the saved job again")
            return {"CANCELLED"}
        runtime.set_message(
            "Prepared job canceled; nothing was sent to Oikodome"
            if self.action == "cancel_prepared"
            else "Marked reviewed for this session; an identical request can be sent again"
            if self.action == "mark_reviewed"
            else "Looking in cloud history; nothing is submitted"
            if self.action == "find_cloud_job"
            else "Recovery requested; no new generation was submitted"
        )
        return {"FINISHED"}


# Shown before linking one listed cloud job to an unconfirmed request.
LINK_MESSAGES = (
    "Oikodome cannot tell which job this request created.",
    "Link only a job you recognize as this request.",
    "Linking cannot be undone and sends no new generation.",
    "Results still wait for your review before changing the scene.",
)
LINK_WIDTH = 520
# Blender keeps only references to dynamic enum strings; hold them here.
_LINK_ITEMS = []


def link_candidates(request_id):
    """The cloud candidates found for this saved job; reads memory only."""
    return runtime.cloud_lookup(request_id)[1]


def _link_items(self, context):
    items = [("NONE", "Choose one job", "Nothing is linked until you choose a job")]
    for candidate in link_candidates(self.request_id):
        title, detail = saved_job_actions.candidate_text(candidate)
        items.append((candidate["job_id"], title, detail))
    _LINK_ITEMS[:] = items
    return _LINK_ITEMS


class OIKODOME_OT_link_cloud_job(bpy.types.Operator):
    bl_idname = "oikodome.link_cloud_job"
    bl_label = "Choose cloud job"
    bl_description = (
        "Link one listed cloud job to this unconfirmed request after review; nothing is submitted"
    )

    context_id: StringProperty(options={"HIDDEN"})
    request_id: StringProperty(options={"HIDDEN"})
    expected_revision: IntProperty(min=0, options={"HIDDEN"})
    job_id: EnumProperty(name="Cloud job", items=_link_items, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        revision, candidates = runtime.cloud_lookup(self.request_id)
        if (
            not candidates
            or self.context_id != runtime.state.job_context_id
            or revision != self.expected_revision
        ):
            self.report({"ERROR"}, "The cloud candidates changed; find them again")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(
            self, width=LINK_WIDTH, title="Link a cloud job?", confirm_text="Link this job"
        )

    def draw(self, context):
        layout = self.layout
        for line in LINK_MESSAGES:
            layout.label(text=line)
        column = layout.column(align=True)
        for candidate in link_candidates(self.request_id):
            title, detail = saved_job_actions.candidate_text(candidate)
            box = column.box()
            box.prop_enum(self, "job_id", candidate["job_id"], text=title)
            box.label(text=detail)

    def execute(self, context):
        if self.job_id == "NONE":
            self.report({"ERROR"}, "Choose one cloud job first; nothing was linked")
            return {"CANCELLED"}
        try:
            runtime.link_cloud_job(
                self.context_id, self.request_id, self.expected_revision, self.job_id
            )
        except OikodomeError as error:
            self.report({"ERROR"}, error.reason)
            return {"CANCELLED"}
        except Exception:
            self.report({"ERROR"}, "Could not link the cloud job; inspect the saved job again")
            return {"CANCELLED"}
        runtime.set_message("Checking the chosen cloud job; nothing new is submitted")
        return {"FINISHED"}


class OIKODOME_OT_read_saved_blockout(bpy.types.Operator):
    bl_idname = "oikodome.read_saved_blockout"
    bl_label = "Read saved Blockout plan"
    bl_description = "Read the complete saved plan for destination review without generating again"
    context_id: StringProperty(options={"HIDDEN"})
    request_id: StringProperty(options={"HIDDEN"})
    expected_revision: IntProperty(min=0, options={"HIDDEN"})

    def execute(self, context):
        try:
            runtime.blockout_recovery(self.context_id).prepare(
                self.request_id, self.expected_revision, context.scene
            )
        except Exception:
            self.report({"ERROR"}, "Could not read the saved plan; inspect the job and connection")
            return {"CANCELLED"}
        runtime.set_message("Reading the saved plan; review its destination before using it")
        return {"FINISHED"}


class OIKODOME_OT_use_saved_blockout(bpy.types.Operator):
    bl_idname = "oikodome.use_saved_blockout"
    bl_label = "Use saved Blockout plan"
    bl_description = "Replace only the reviewed scene's stored plan without generating or building"
    bl_options = {"REGISTER", "UNDO"}
    context_id: StringProperty(options={"HIDDEN"})
    review_id: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    scene_name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    element_count: IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    group_count: IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    replaces_plan: BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        try:
            recovery = runtime.blockout_recovery(self.context_id)
            summary = recovery.status(self.review_id)
            if summary["state"] != "ready":
                raise ValueError("The plan is not ready")
            self._recovery = recovery
            self.scene_name = summary["scene"]
            self.element_count, self.group_count = summary["elements"], summary["groups"]
            self.replaces_plan = summary["replaces_plan"]
        except Exception:
            self.report({"ERROR"}, "Read and review the saved plan again")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"Scene: {self.scene_name}", icon="SCENE_DATA")
        layout.label(text=f"Plan: {self.element_count} elements in {self.group_count} groups")
        if self.replaces_plan:
            layout.label(text="Replace this scene's existing stored plan.", icon="ERROR")
        layout.label(text="Keep existing geometry unchanged; no new generation.")
        layout.label(text="Choose Build plan separately to update geometry.")
        layout.label(text="Use Blender Undo to restore the previous plan.")

    def cancel(self, context):
        recovery = getattr(self, "_recovery", None)
        if recovery is not None:
            recovery.discard(self.review_id)

    def execute(self, context):
        try:
            runtime.blockout_recovery(self.context_id).apply(self.review_id)
        except Exception:
            self.report({"ERROR"}, "The saved plan or destination changed; review it again")
            return {"CANCELLED"}
        runtime.set_message("Saved plan ready; choose Build plan to update geometry")
        return {"FINISHED"}


def workflow_steps(record):
    """The owner's in-memory step projection for one of its workflow views, or None.

    No step projection exists since the ModelJobs views were removed: the
    session owns recovery state, not workflow views, so no waiting step is
    projected until a view owner returns.
    """
    return None


def result_actions(record):
    """Describe one view's saved-job controls from in-memory state, without I/O."""
    review = None
    if "recover_blockout" in record.meta.get("recovery_actions", ()):
        jobs = runtime.state.blockout_jobs
        review = jobs.recovery.current(record.local_id, bpy.context.scene) if jobs else None
    return saved_job_actions.describe(
        record,
        runtime.state.job_context_id,
        RESULT_TYPES,
        blockout_review=review,
        workflow_steps=workflow_steps(record),
        listening=result_media.controller.listening(record.local_id),
    )


def draw_action(layout, item):
    """Draw one descriptor; its operator performs any confirmation or review."""
    if item.operator is None:
        layout.label(text=item.label, icon=item.icon)
        return
    operator = layout.operator(item.operator, text=item.label, icon=item.icon)
    for name, value in item.properties:
        setattr(operator, name, value)


def draw_controls(layout, record):
    """Draw the view's descriptors, review previews and selected waveform from cached state."""
    row_key = row = None
    for item in result_actions(record):
        if not item.row:
            row_key = None
            draw_action(layout, item)
            continue
        if item.row != row_key:
            row_key, row = item.row, layout.row(align=True)
        draw_action(row, item)
    # Waiting workflow steps: Load previews and the review asset icons.
    review_previews.draw_step_previews(layout, record)
    result_media.draw(layout, record)


CLASSES = (
    OIKODOME_OT_inspect_saved_jobs,
    OIKODOME_OT_open_log,
    OIKODOME_OT_recover_job,
    OIKODOME_OT_link_cloud_job,
    OIKODOME_OT_read_saved_blockout,
    OIKODOME_OT_use_saved_blockout,
)


def register():
    missing = runtime.check_recovery_interface()
    if missing:
        raise RuntimeError("Oikodome recovery interface is incomplete: " + ", ".join(missing))
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
