# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Saved-job action descriptors shared by native result surfaces, without Blender."""

import ast
import itertools
from pathlib import Path
from types import SimpleNamespace

import pytest

from oikodome.core.jobs.playback import PLAYBACK_TYPES
from oikodome.core.ui import saved_job_actions as sja

ROOT = Path(__file__).resolve().parents[2]
TYPES = sja.ResultTypes()
PLAYABLE = sja.ResultTypes(
    playback={media_type: kind for media_type, (kind, _) in PLAYBACK_TYPES.items()},
)
CONTEXT = "context-token"
JOB = (("context_id", CONTEXT), ("request_id", "request"), ("expected_revision", 7))


def view(actions=(), state="remote", assets=(), **meta):
    return SimpleNamespace(
        local_id="request",
        asset_ids=[asset_id for asset_id, _ in assets],
        asset_types=dict(assets),
        meta={
            "shared_job": True,
            "saved_revision": 7,
            "saved_state": state,
            "recovery_actions": tuple(actions),
            **meta,
        },
    )


def rows(items):
    """Compact golden form: (key, group, operator, label, icon, properties)."""
    return [
        (item.key, item.group, item.operator, item.label, item.icon, dict(item.properties))
        for item in items
    ]


def recover(action, group):
    return (
        action,
        group,
        "oikodome.recover_job",
        sja.LABELS[action],
        "NONE",
        dict(JOB, action=action),
    )


# Saved-result application actions retired in 0.14.3 with their operators.
RETIRED_APPLICATION_ACTIONS = (
    "import_images",
    "import_media",
    "import_model",
    "apply_world",
    "restore_world",
    "apply_material",
    "apply_mesh",
    "apply_mesh_source",
    "use_first_frame",
)
VOCABULARY = (*sja.RECOVERY_ACTIONS, "recover_blockout")
ASSETS = (
    ("clip", "video/webm"),
    ("panorama", "image/exr"),
    ("mesh", "model/gltf-binary"),
    ("still", "image/png"),
)
AWAITING = (
    "awaiting_review",
    "status",
    None,
    "Downloaded result awaits application review",
    "INFO",
    {},
)
REUSE = ("reuse", "status", None, "Reuse saved results", "FILE_REFRESH", {})


def test_unshared_or_unprojected_views_offer_nothing():
    assert sja.describe(view(("refresh",), shared_job=False), CONTEXT, TYPES) == ()
    unprojected = view(("refresh",))
    del unprojected.meta["saved_revision"]
    assert sja.describe(unprojected, CONTEXT, TYPES) == ()
    assert sja.describe(view(()), CONTEXT, TYPES) == ()


def test_recovery_controls_dispatch_the_recovery_operator_with_their_action():
    items = sja.describe(view(("refresh", "resume", "cancel")), CONTEXT, TYPES)
    assert rows(items) == [
        recover("refresh", "recover"),
        recover("resume", "recover"),
        recover("cancel", "cancel"),
    ]
    for action, group in (
        ("cancel_prepared", "cancel"),
        ("recover_download", "recover"),
        ("mark_reviewed", "recover"),
        ("find_cloud_job", "recover"),
    ):
        state = "prepared" if action == "cancel_prepared" else "downloading"
        assert rows(sja.describe(view((action,), state), CONTEXT, TYPES)) == [
            recover(action, group)
        ]
    assert sja.LABELS["cancel_prepared"] == "Cancel prepared job"
    assert sja.LABELS["cancel"] == "Cancel generation"
    assert sja.LABELS["stop_download"] == "Stop download"


def test_removed_recovery_actions_have_no_saved_job_control():
    # No session-owned command exists for these yet, so no view may offer them.
    for action in ("stop_download", "retry_receipt", "read_prompt_text"):
        with pytest.raises(ValueError, match="No saved-job control"):
            sja.describe(view((action,), "downloading"), CONTEXT, TYPES)


def test_retired_application_actions_have_no_saved_job_control():
    # Retired in 0.14.3 with their operators: no lane produces these saved
    # results and no projection offers them, so no view may offer them.
    for action in RETIRED_APPLICATION_ACTIONS:
        with pytest.raises(ValueError, match="No saved-job control"):
            sja.describe(view((action,), "ready", ASSETS), CONTEXT, TYPES)


def test_waiting_workflow_step_is_a_status_row_before_the_recovery_controls():
    items = sja.describe(view(("review_step", "refresh", "resume")), CONTEXT, TYPES)
    assert rows(items) == [
        ("review_step", "status", None, "Workflow waits for your decision", "INFO", {}),
        recover("refresh", "recover"),
        recover("resume", "recover"),
    ]
    # The row keeps the ModelJobs and MCP action name but grants no control.
    assert items[0].action == "review_step" and items[0].operator is None


def step(node_id="check", node_type="user-approval", **fields):
    values = {
        "node_id": node_id,
        "node_type": node_type,
        "iteration_index": None,
        "items": (),
        "minimum": None,
        "maximum": None,
        "actions": ("approve", "reject"),
        "blocked": "",
        "review_id": f"review-{node_id}",
        **fields,
    }
    return SimpleNamespace(**values)


def workflow_view(actions=("review_step", "refresh", "resume"), state="remote", **meta):
    subject = view(actions, state, **meta)
    subject.kind = "workflow"
    return subject


def review(label, node_id):
    return (
        f"review_step:{label}",
        "decide",
        "oikodome.review_workflow_step",
        None,
        "NONE",
        dict(JOB, node_id=node_id, review_id=f"review-{node_id}"),
    )


WAITING = ("review_step", "status", None, "Workflow waits for your decision", "INFO", {})
RUNNING = [
    ("workflow_running", "status", None, "Oikodome cannot cancel a running", "INFO", {}),
    ("workflow_running:1", "status", None, "workflow step; it finishes or pauses", "NONE", {}),
    ("workflow_running:2", "status", None, "at its next approval or selection.", "NONE", {}),
]


def test_each_waiting_step_gets_a_review_control_with_its_binding():
    selection = step(
        "pick",
        "user-selection",
        items=("a", "b", "c"),
        minimum=1,
        maximum=2,
        actions=("select", "reject"),
        iteration_index=0,
    )
    exact = step(
        "one",
        "user-selection",
        items=("a", "b"),
        minimum=1,
        maximum=1,
        actions=("select", "reject"),
    )
    blocked = step(
        "loop",
        "user-selection",
        items=("a",),
        minimum=1,
        maximum=1,
        actions=("reject",),
        blocked="loop",
    )
    unsendable = step("bad id ", actions=(), blocked="unidentified")
    steps = sja.WorkflowSteps(7, (step(), selection, exact, blocked, unsendable))
    items = sja.describe(workflow_view(), CONTEXT, TYPES, workflow_steps=steps)
    expected = [
        WAITING,
        review(0, "check"),
        review(1, "pick"),
        review(2, "one"),
        review(3, "loop"),
        ("review_step:4", "status", None, "This step cannot be decided here", "ERROR", {}),
        recover("refresh", "recover"),
        recover("resume", "recover"),
    ]
    labels = {
        1: "Review approval",
        2: "Choose 1 to 2 of 3 (loop index 0)",
        3: "Choose 1 of 2",
        4: "Review blocked selection",
    }
    for index, label in labels.items():
        expected[index] = expected[index][:3] + (label,) + expected[index][4:]
    assert rows(items) == expected
    # No cancellation notice while a step waits: rejecting it is the way to stop.
    assert not any(item.key.startswith("workflow_running") for item in items)


def test_steps_projected_for_another_revision_offer_no_control():
    stale = sja.WorkflowSteps(6, (step(),))
    items = sja.describe(workflow_view(), CONTEXT, TYPES, workflow_steps=stale)
    assert rows(items) == [WAITING, recover("refresh", "recover"), recover("resume", "recover")]
    # Without the owner's projection the status row stays, without controls.
    assert rows(sja.describe(workflow_view(), CONTEXT, TYPES))[0] == WAITING


def test_running_workflow_without_waiting_step_explains_that_it_cannot_be_canceled():
    plain = workflow_view(("refresh", "resume"))
    items = sja.describe(plain, CONTEXT, TYPES, workflow_steps=sja.WorkflowSteps())
    assert rows(items) == [recover("refresh", "recover"), recover("resume", "recover"), *RUNNING]
    assert all(item.operator is None for item in items if item.key.startswith("workflow_running"))
    # The owner is not needed for the notice, and a refresh in flight keeps it.
    assert rows(sja.describe(workflow_view(()), CONTEXT, TYPES)) == RUNNING
    # A refresh in flight hides the controls but a projected step still waits.
    waiting = sja.WorkflowSteps(7, (step(),))
    assert sja.describe(workflow_view(()), CONTEXT, TYPES, workflow_steps=waiting) == ()
    # Model jobs, and workflow jobs no longer running, never show it.
    model = view(("refresh", "resume", "cancel"))
    model.kind = "model"
    assert "workflow_running" not in {item.key for item in sja.describe(model, CONTEXT, TYPES)}
    for state in ("succeeded", "ready", "canceled", "prepared"):
        finished = workflow_view((), state)
        keys = {item.key for item in sja.describe(finished, CONTEXT, TYPES)}
        assert not any(key.startswith("workflow_running") for key in keys), state


def test_a_decision_in_flight_and_its_error_are_status_rows():
    sending = sja.WorkflowSteps(7, (step(),), deciding=True)
    items = sja.describe(workflow_view(()), CONTEXT, TYPES, workflow_steps=sending)
    assert rows(items) == [
        ("decision_sending", "status", None, "Sending your decision...", "TIME", {}),
    ]
    error = (
        "Decision outcome unknown; refresh the job and do not repeat the decision until the "
        "step is shown again"
    )
    failed = sja.WorkflowSteps(7, (), error=error)
    items = sja.describe(
        workflow_view(("refresh", "resume")), CONTEXT, TYPES, workflow_steps=failed
    )
    errors = [item for item in items if item.key.startswith("decision_error")]
    # The whole message is drawn, wrapped, never clipped to one line.
    assert " ".join(item.label for item in errors) == error
    assert [item.icon for item in errors] == ["ERROR"] + ["NONE"] * (len(errors) - 1)
    assert all(len(item.label) <= sja.NOTE_WIDTH and item.action == "" for item in errors)
    assert {item.key.partition(":")[0] for item in errors} <= sja.DECISION_ROWS
    # Other jobs never draw a workflow decision row.
    model = view(("refresh",))
    model.kind = "model"
    assert sja.describe(model, CONTEXT, TYPES, workflow_steps=failed) == sja.describe(
        model, CONTEXT, TYPES
    )


def test_review_labels_name_what_the_step_asks_for():
    assert sja.step_label(step()) == "Review approval"
    assert sja.step_label(step(iteration_index=3)) == "Review approval (loop index 3)"
    many = step("pick", "user-selection", items=("a",) * 5, minimum=2, maximum=100)
    assert sja.step_label(many) == "Choose 2 to 5 of 5"
    unreadable = step("pick", "user-selection", blocked="unsupported", actions=("reject",))
    assert sja.step_label(unreadable) == "Review blocked selection"


def test_applied_results_show_reuse_only_with_a_reuse_action():
    assert sja.describe(view((), "applied"), CONTEXT, TYPES) == ()
    reuse = sja.describe(view(("recover_blockout",), "applied"), CONTEXT, TYPES)
    assert rows(reuse)[0] == REUSE
    assert [item.key for item in reuse] == ["reuse", "recover_blockout"]


@pytest.mark.parametrize(
    ("review", "expected"),
    [
        (
            None,
            [
                (
                    "recover_blockout",
                    "recover",
                    "oikodome.read_saved_blockout",
                    "Read saved Blockout plan",
                    "NONE",
                    dict(JOB),
                )
            ],
        ),
        (
            SimpleNamespace(task=object(), phase="READING", identifier="review"),
            [
                (
                    "recover_blockout:reading",
                    "status",
                    None,
                    "Reading saved plan...",
                    "TIME",
                    {},
                )
            ],
        ),
        (
            SimpleNamespace(task=None, phase="READY", identifier="review"),
            [
                (
                    "recover_blockout:use",
                    "apply",
                    "oikodome.use_saved_blockout",
                    "Use saved Blockout plan",
                    "NONE",
                    {"context_id": CONTEXT, "review_id": "review"},
                )
            ],
        ),
        (
            SimpleNamespace(task=None, phase="ERROR", identifier="review"),
            [
                (
                    "recover_blockout:error",
                    "status",
                    None,
                    "Plan needs review; check job and destination",
                    "ERROR",
                    {},
                ),
                (
                    "recover_blockout",
                    "recover",
                    "oikodome.read_saved_blockout",
                    "Read saved Blockout plan",
                    "NONE",
                    dict(JOB),
                ),
            ],
        ),
    ],
)
def test_blockout_recovery_follows_the_current_scene_review(review, expected):
    items = sja.describe(view(("recover_blockout",), "succeeded"), CONTEXT, TYPES, review)
    assert rows(items) == expected
    assert all(item.action == "recover_blockout" for item in items)


def test_every_offered_action_is_described_with_unique_keys_and_its_action_name():
    for state, length in itertools.product(("ready", "applied"), (1, 2)):
        for actions in itertools.combinations(VOCABULARY, length):
            items = sja.describe(view(actions, state, ASSETS), CONTEXT, TYPES)
            keys = [item.key for item in items]
            assert len(keys) == len(set(keys)), actions
            offered = {item.action for item in items if item.operator is not None}
            assert offered == set(actions), actions
            for item in items:
                assert item.group in {
                    "recover",
                    "cancel",
                    "apply",
                    "receipt",
                    "decide",
                    "prefill",
                    "status",
                }
                assert (item.operator is None) == (item.group == "status")
                if item.operator is not None:
                    assert dict(item.properties)["context_id"] == CONTEXT
                    assert item.icon == "NONE" and "_" not in item.label


def test_unknown_actions_fail_instead_of_disappearing():
    with pytest.raises(ValueError, match="describes action 'import_everything'"):
        sja.describe(view(("import_everything",)), CONTEXT, TYPES)


def test_descriptors_are_immutable_and_reading_does_not_change_the_view():
    subject = view(("recover_blockout",), "ready", (("mesh", "model/gltf-binary"),))
    before = (list(subject.asset_ids), dict(subject.asset_types), dict(subject.meta))
    item = sja.describe(subject, CONTEXT, TYPES)[0]
    with pytest.raises(AttributeError):
        item.label = "Changed"
    assert (subject.asset_ids, subject.asset_types, subject.meta) == before
    # Result types hold a mapping yet stay usable as a key, by identity.
    assert {TYPES: True}[TYPES] and TYPES != sja.ResultTypes(playback={})


def test_core_descriptor_source_stays_free_of_blender():
    tree = ast.parse((ROOT / "oikodome/core/ui/saved_job_actions.py").read_text())
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add((node.module or "").split(".")[0])
    assert modules == {"collections", "costs", "dataclasses", "textwrap"}


def test_session_import_notices_are_status_rows_after_the_controls():
    notices = ("Shown as points: 12 of 40 splats", "This SPZ declares extensions; check its axes")
    subject = view(("recover_blockout",), "applied", import_notices=notices)
    items = sja.describe(subject, CONTEXT, TYPES)
    assert [(item.key, item.group, item.operator, item.label, item.icon) for item in items] == [
        ("reuse", "status", None, "Reuse saved results", "FILE_REFRESH"),
        (
            "recover_blockout",
            "recover",
            "oikodome.read_saved_blockout",
            "Read saved Blockout plan",
            "NONE",
        ),
        ("import_notice:0", "status", None, notices[0], "INFO"),
        ("import_notice:1", "status", None, notices[1], "INFO"),
    ]


def prefill(asset_id, index):
    return (
        f"make_hdri:{asset_id}",
        "prefill",
        sja.HDRI_OPERATOR,
        f"Make HDRI ({index})",
        "NONE",
        dict(JOB, asset_id=asset_id),
    )


def test_saved_360_results_are_labelled_and_ldr_ones_prefill_make_hdri():
    panoramas = {"flat": "ldr", "exr": "hdr", "second": "ldr"}
    subject = view(
        (),
        "ready",
        (
            ("flat", "image/png"),
            ("exr", "image/aces"),
            ("plain", "image/png"),
            ("second", "image/jpeg"),
        ),
        panoramas=panoramas,
        panorama_inputs=("flat", "second"),
    )
    items = rows(sja.describe(subject, CONTEXT, TYPES))
    assert items[0] == ("panorama", "status", None, "360 panorama and HDR environment", "WORLD", {})
    assert items[1:] == [
        prefill("flat", 1),
        prefill("second", 2),
        (
            "awaiting_review",
            "status",
            None,
            "Downloaded result awaits application review",
            "INFO",
            {},
        ),
    ]


def play(asset_id, index, kind, playing=False):
    if kind == "video":
        return [
            (
                f"play:{asset_id}",
                "playback",
                "oikodome.play_saved_media",
                f"Play video ({index})",
                "NONE",
                dict(JOB, asset_id=asset_id, player="SYSTEM"),
            ),
            (
                f"play_in_blender:{asset_id}",
                "playback",
                "oikodome.play_saved_media",
                f"Play in Blender ({index})",
                "NONE",
                dict(JOB, asset_id=asset_id, player="BLENDER"),
            ),
        ]
    if playing:
        stop = dict(JOB, asset_id=asset_id)
        del stop["expected_revision"]
        toggle = (
            f"stop_audio:{asset_id}",
            "playback",
            "oikodome.stop_saved_audio",
            f"Stop audio ({index})",
            "NONE",
            stop,
        )
    else:
        toggle = (
            f"play:{asset_id}",
            "playback",
            "oikodome.play_saved_audio",
            f"Play audio ({index})",
            "NONE",
            dict(JOB, asset_id=asset_id),
        )
    return [
        toggle,
        (
            f"waveform:{asset_id}",
            "playback",
            "oikodome.preview_saved_waveform",
            f"Waveform ({index})",
            "NONE",
            dict(JOB, asset_id=asset_id),
        ),
        (
            f"system_player:{asset_id}",
            "playback",
            "oikodome.play_saved_media",
            f"Open in system player ({index})",
            "NONE",
            dict(JOB, asset_id=asset_id, player="SYSTEM"),
        ),
    ]


def test_downloaded_media_offer_players_waveform_and_the_system_player_in_rows():
    assets = (
        ("clip", "video/mp4"),
        ("texture", "image/png"),
        ("sound", "audio/wav"),
        ("mesh", "model/gltf-binary"),
        ("stem", "audio/flac"),
    )
    items = sja.describe(view((), "ready", assets), CONTEXT, PLAYABLE)
    assert rows(items) == [
        *play("clip", 1, "video"),
        *play("sound", 3, "audio"),
        *play("stem", 5, "audio"),
        AWAITING,
    ]
    playback = [item for item in items if item.group == "playback"]
    # Video: one row. Audio: Play audio and Waveform, then the system player.
    assert [item.row for item in playback] == [
        "playback:clip",
        "playback:clip",
        "playback:sound",
        "playback:sound",
        "system:sound",
        "playback:stem",
        "playback:stem",
        "system:stem",
    ]
    assert all(not item.row for item in items if item.group != "playback")
    # Not job actions: MCP job_status never reports them.
    assert {item.action for item in playback} == {
        "play",
        "play_in_blender",
        "waveform",
        "system_player",
    }
    assert not {item.action for item in playback} & set(VOCABULARY)


def test_the_playing_audio_result_offers_stop_and_the_others_play():
    assets = (("clip", "video/mp4"), ("sound", "audio/wav"), ("stem", "audio/flac"))
    subject = view((), "ready", assets)
    items = sja.describe(subject, CONTEXT, PLAYABLE, listening="stem")
    assert rows(items) == [
        *play("clip", 1, "video"),
        *play("sound", 2, "audio"),
        *play("stem", 3, "audio", playing=True),
        AWAITING,
    ]
    assert "stop_audio" not in VOCABULARY
    # A video or another job's asset never turns into Stop.
    for listening in ("clip", "absent", None):
        described = sja.describe(subject, CONTEXT, PLAYABLE, listening=listening)
        assert all(item.action != "stop_audio" for item in described)


@pytest.mark.parametrize("state", ["applying", "apply_failed", "applied"])
def test_playback_stays_available_for_interrupted_and_applied_results(state):
    items = sja.describe(view((), state, (("clip", "video/webm"),)), CONTEXT, PLAYABLE)
    assert [item.key for item in items if item.group == "playback"] == [
        "play:clip",
        "play_in_blender:clip",
    ]


@pytest.mark.parametrize(
    ("kinds", "label"),
    [
        ({"a": "ldr"}, "360 panorama (LDR)"),
        ({"a": "hdr"}, "360 HDR environment (OpenEXR)"),
        ({"a": "ldr", "b": "hdr"}, "360 panorama and HDR environment"),
    ],
)
def test_panorama_label_never_calls_an_ldr_result_hdr(kinds, label):
    items = sja.describe(view((), "applied", panoramas=kinds), CONTEXT, TYPES)
    assert [(item.key, item.label) for item in items] == [("panorama", label)]


@pytest.mark.parametrize("state", ["remote", "downloading", "applying", "download_failed"])
def test_make_hdri_waits_for_a_settled_downloaded_result(state):
    subject = view((), state, panoramas={"flat": "ldr"}, panorama_inputs=("flat",))
    items = sja.describe(subject, CONTEXT, TYPES)
    assert [item.key for item in items] == ["panorama"]


@pytest.mark.parametrize("state", sorted(sja.PREFILL_STATES))
def test_make_hdri_is_offered_on_settled_states_and_absent_without_ldr_inputs(state):
    with_input = sja.describe(
        view((), state, panoramas={"flat": "ldr"}, panorama_inputs=("flat",)), CONTEXT, TYPES
    )
    assert [item.key for item in with_input if item.group == "prefill"] == ["make_hdri:flat"]
    hdr_only = sja.describe(view((), state, panoramas={"exr": "hdr"}), CONTEXT, TYPES)
    assert all(item.group != "prefill" for item in hdr_only)


def test_views_without_projection_keep_their_previous_descriptors():
    plain = view(("recover_blockout",), "ready", (("image", "image/png"),))
    assert [item.key for item in sja.describe(plain, CONTEXT, TYPES)] == [
        "recover_blockout",
        "awaiting_review",
    ]


@pytest.mark.parametrize(
    "state", ["prepared", "remote", "succeeded", "downloading", "download_failed", "canceled"]
)
def test_results_that_are_not_saved_locally_offer_no_playback(state):
    items = sja.describe(view(("resume",), state, (("clip", "video/mp4"),)), CONTEXT, PLAYABLE)
    assert [item for item in items if item.group == "playback"] == []


def test_playback_needs_owner_media_types_and_a_shared_projection():
    assets = (("clip", "video/mp4"), ("sound", "audio/wav"))
    assert [item.group for item in sja.describe(view((), "ready", assets), CONTEXT, TYPES)] == [
        "status"
    ]
    assert sja.describe(view((), "ready", assets, shared_job=False), CONTEXT, PLAYABLE) == ()
    unrevised = view((), "ready", assets)
    del unrevised.meta["saved_revision"]
    assert sja.describe(unrevised, CONTEXT, PLAYABLE) == ()


def test_unconfirmed_submission_offers_lookup_link_and_review_with_its_lookup_note():
    items = sja.describe(
        view(
            ("find_cloud_job", "link_cloud_job", "mark_reviewed"),
            "uncertain",
            cloud_lookup="2 possible cloud jobs found",
        ),
        CONTEXT,
        TYPES,
    )
    assert [(item.key, item.operator, item.label) for item in items] == [
        ("cloud_lookup", None, "2 possible cloud jobs found"),
        ("find_cloud_job", sja.RECOVER_OPERATOR, "Find in cloud history"),
        ("link_cloud_job", sja.LINK_OPERATOR, "Choose cloud job..."),
        ("mark_reviewed", sja.RECOVER_OPERATOR, "Mark reviewed"),
    ]
    assert dict(items[1].properties)["action"] == "find_cloud_job"
    # The link operator opens its own choice and confirmation; it names no job here.
    assert items[2].properties == JOB
    looking = sja.describe(
        view((), "uncertain", cloud_lookup="Looking in cloud history...", cloud_lookup_icon="TIME"),
        CONTEXT,
        TYPES,
    )
    assert [(item.label, item.icon, item.operator) for item in looking] == [
        ("Looking in cloud history...", "TIME", None)
    ]


def test_read_prompt_text_offers_a_preview_and_a_copy_control_for_each_text():
    long = "word " * 60
    items = sja.describe(
        view((), "succeeded", prompt_texts=("A copper kettle", long)),
        CONTEXT,
        TYPES,
    )
    copies = [item for item in items if item.operator == sja.COPY_OPERATOR]
    assert [dict(item.properties)["text"] for item in copies] == ["A copper kettle", long]
    assert [item.label for item in copies] == ["Copy prompt text (1)", "Copy prompt text (2)"]
    previews = [item.label for item in items if item.key.startswith("prompt_text:")]
    assert previews[0] == "A copper kettle"
    assert all(len(line) <= sja.NOTE_WIDTH for line in previews)
    assert "..." in " ".join(previews)


@pytest.mark.parametrize(
    ("candidate", "title"),
    [
        (
            {"seconds_after_claim": 1.5, "status": "success", "cost": "0.25"},
            "Created 1.5 s after sending, finished, 0.25 CU",
        ),
        (
            {"seconds_after_claim": -60.0, "status": "in-progress"},
            "Created 1 min before sending, generating",
        ),
        (
            {"seconds_after_claim": 7200.0, "status": "failure"},
            "Created 2.0 h after sending, failed",
        ),
        (
            {"created_at": "2026-10-14T21:18:12.500Z", "status": "pending", "cost": "12345"},
            "Created 2026-10-14 21:18 UTC, queued, 12.3K CU",
        ),
        ({"status": "exploded"}, "Creation time unknown, unknown state"),
        (
            {"seconds_after_claim": 0.0, "status": "success", "cost": "not a number"},
            "Created 0 s after sending, finished, cost unavailable",
        ),
    ],
)
def test_candidate_text_describes_without_suggesting_a_match(candidate, title):
    assert sja.candidate_text(candidate) == (title, "No prompt text")
    assert sja.candidate_text({**candidate, "prompt": "a kettle"})[1] == "a kettle"
