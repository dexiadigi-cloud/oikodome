# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The in-place edit a saved Edit 3D job's review starts from. No bpy.

A job's Edit 3D task is the one it was submitted with when that task lists the
job's model, otherwise the model's only task. A model that serves two tasks
(Rodin Bang retextures and splits into parts) has no task of its own. The task
picks the default saved mesh-edit policy; an unknown model and an ambiguous one
keep REMESH, which the review reports as not derived from the job. ANIMATE also
depends on the captured source, which the caller checks: see `animate_policy`.
The default only starts a review: an explicit choice always replaces it.
"""

from dataclasses import dataclass

# Edit 3D tasks whose results a saved mesh edit applies in place, by policy.
TASK_POLICIES = {
    "REMESH": "REMESH",
    "RETEXTURE": "RETEXTURE",
    "UV": "UV",
    "RIG": "RIG",
    "PARTS": "PARTS",
}
FALLBACK_POLICY = "REMESH"
# Several captured objects edited together keep their geometry, so an unknown
# job starts them on the least destructive of their edits instead.
SEVERAL_SOURCES_FALLBACK = "UV"


@dataclass(frozen=True)
class DefaultPolicy:
    """The starting policy, and the job's Edit 3D task when one is known."""

    policy: str
    task: str | None = None
    # Whether the policy follows the task; False keeps the fallback.
    derived: bool = False


EDIT3D_TASKS = (
    (
        "REMESH",
        "Remesh",
        "Clean quad or triangle topology at a target polycount",
        ("model_tripo-retopology", "model_meshy-remesh", "model_tencent-smarttopology"),
    ),
    (
        "RETEXTURE",
        "Retexture",
        "New textures and materials for the mesh, from a prompt or a style image",
        (
            "model_meshy-7-retexture",
            "model_tripo-v3-0-texturing",
            "model_trellis-2-retexture",
            "model_tencent-texture-edit",
            "model_rodin-hyper3d-bang",
            "model_tripo-stylization",
            "model_hitem-3d-multicolor",
            "model_meshy-retexture",
        ),
    ),
    ("UV", "UV Unwrap", "New UV layout", ("model_meshy-uv-unwrap", "model_tencent-uv-unwrapping")),
    (
        "RIG",
        "Rigging",
        "A skeleton and skin weights for a character",
        (
            "model_meshy-rigging",
            "model_tripo-rigging-v2-5",
            "model_tripo-rigging-v1",
            "model_cartwheel-character-rigging",
        ),
    ),
    (
        "ANIMATE",
        "Animate",
        "An animated version of a rigged character",
        ("model_meshy-animation", "model_cartwheel-text-to-motion"),
    ),
    (
        "PARTS",
        "Parts",
        "Split the mesh into semantic parts",
        (
            "model_tripo-segmentation-v2",
            "model_tripo-segmentation-v1",
            "model_hunyuan-3d-part",
            "model_hitem-3d-split",
            "model_rodin-hyper3d-bang",
        ),
    ),
    ("ALL", "All", "Every model that takes a mesh as input", ()),
)


def model_tasks(model_id):
    """The Edit 3D tasks that list this model, in catalog order."""
    return tuple(task for task, _label, _description, models in EDIT3D_TASKS if model_id in models)


def task_label(task):
    """The task's display name, such as Retexture or UV Unwrap."""
    return next((label for task_id, label, _d, _m in EDIT3D_TASKS if task_id == task), task)


def job_task(model_id, submitted_task=None):
    """The submitted task when it lists the model, else the model's only task, else None."""
    tasks = model_tasks(model_id)
    if submitted_task in tasks:
        return submitted_task
    return tasks[0] if len(tasks) == 1 else None


def animate_policy(skinned):
    """An Animate job's starting policy for a source skinned to an armature or not.

    An Animate result is a re-rigged character with its clips: a skinned source
    keeps its rig and takes the clips, any other mesh adopts the returned rig.
    """
    return "ANIMATE" if skinned else "RIG"


def default_policy(model_id, submitted_task=None):
    """The policy a saved mesh-edit review starts from, before any source check.

    ANIMATE keeps the fallback here; the caller applies `animate_policy`.
    """
    task = job_task(model_id, submitted_task)
    policy = TASK_POLICIES.get(task)
    if policy is None:
        return DefaultPolicy(FALLBACK_POLICY, task)
    return DefaultPolicy(policy, task, derived=True)
