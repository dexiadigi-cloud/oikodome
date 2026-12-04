# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""P1 panel feedback: cancel, honest status, and local job inspection.

Regression coverage for the 2026-10-25 live retest: a running
panel job can be canceled, busy labels name the phase and show
elapsed seconds, the built plan no longer reads as pending, the
Spark approve button no longer promises an unseen artifact, and
"Inspect saved jobs" reads the local store instead of calling
the hosted listing the de-Scenario pass deleted.
"""

import re
import sys
import time
import types
from types import SimpleNamespace

import pytest

from oikodome.core.api.errors import OikodomeError


def _fake_class(name):
    return type(name, (), {"__init__": lambda self, *args, **kwargs: None})


class _FakeModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        submodule = sys.modules.get(f"{self.__name__}.{name}")
        if submodule is not None:
            return submodule
        value = _fake_class(name) if name[:1].isupper() else (lambda *args, **kwargs: None)
        setattr(self, name, value)
        return value


_FAKE_MODULES = (
    "bpy",
    "bpy.props",
    "bpy.app",
    "bpy.app.handlers",
    "bpy.types",
    "bpy.utils",
    "bpy.utils.previews",
    "bpy.ops",
    "bpy.data",
    "bpy.context",
    "bmesh",
    "blf",
    "mathutils",
    "mathutils.bvhtree",
    "mathutils.geometry",
    "mathutils.kdtree",
)


@pytest.fixture
def fake_bpy(monkeypatch):
    for name in _FAKE_MODULES:
        module = _FakeModule(name)
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)
    return sys.modules["bpy"]


class _Row:
    def __init__(self, layout):
        self.layout = layout
        self.enabled = True

    def operator(self, *args, **kwargs):
        return self.layout.operator(*args, **kwargs)


class _Layout:
    def __init__(self):
        self.labels = []
        self.ops = []

    def label(self, text="", icon="NONE"):
        self.labels.append(text)

    def row(self):
        return _Row(self)

    def operator(self, idname, text="", icon="NONE"):
        op = SimpleNamespace()
        self.ops.append((idname, text))
        return op


def _blockout_jobs():
    from oikodome.blender import blockout_jobs

    jobs = blockout_jobs.BlockoutJobs.__new__(blockout_jobs.BlockoutJobs)
    jobs.session = SimpleNamespace(active=True)
    jobs.store = SimpleNamespace()
    jobs.actions = {}
    return jobs


def _prompt_jobs():
    from oikodome.blender import prompt_jobs

    jobs = prompt_jobs.PromptJobs.__new__(prompt_jobs.PromptJobs)
    jobs.session = SimpleNamespace(active=True)
    jobs.store = SimpleNamespace()
    jobs.actions = {}
    return jobs


def test_blockout_cancel_stops_a_busy_job(fake_bpy):
    from oikodome.blender import blockout_jobs

    jobs = _blockout_jobs()
    item = blockout_jobs.BlockoutAction("id-1", SimpleNamespace(), "DESIGN", (), object())
    item.phase = "POLLING"
    jobs.actions[item.identifier] = item

    jobs.cancel(item.scene)

    assert item.phase == "ERROR"
    assert item.error == blockout_jobs.USER_CANCELED
    assert item.task is None


def test_blockout_cancel_refuses_when_idle(fake_bpy):
    from oikodome.blender import blockout_jobs

    jobs = _blockout_jobs()
    item = blockout_jobs.BlockoutAction("id-1", SimpleNamespace(), "DESIGN", (), object())
    item.phase = "DONE"
    jobs.actions[item.identifier] = item

    with pytest.raises(OikodomeError):
        jobs.cancel(item.scene)


def test_prompt_cancel_stops_a_busy_job(fake_bpy):
    from oikodome.blender import prompt_jobs

    jobs = _prompt_jobs()
    item = prompt_jobs.PromptAction(
        "id-1", SimpleNamespace(), "image", "GENERATE", "seed", "model", object()
    )
    item.phase = "SUBMITTING"
    jobs.actions[item.identifier] = item

    jobs.cancel(item.scene, "image")

    assert item.phase == "ERROR"
    assert item.error == prompt_jobs.USER_CANCELED
    assert item.task is None


def test_inspect_saved_jobs_reads_the_local_store(fake_bpy, monkeypatch):
    from oikodome.blender import job_recovery, runtime
    from oikodome.core.jobs.store import JobState

    stored = SimpleNamespace(
        intent=SimpleNamespace(request_id="r1", operation="prompt"),
        state=JobState.UNCERTAIN,
        claimed_at=None,
    )
    store = SimpleNamespace(records=lambda: [stored])
    seen = []
    monkeypatch.setattr(runtime, "ensure_job_store", lambda: store)
    monkeypatch.setattr(runtime, "local_config", lambda: SimpleNamespace(model="model-x"))
    monkeypatch.setattr(runtime, "show_job_views", lambda records: seen.extend(records))
    reports = []
    op = job_recovery.OIKODOME_OT_inspect_saved_jobs()
    op.report = lambda *args: reports.append(args)

    assert op.execute(SimpleNamespace()) == {"FINISHED"}
    assert len(seen) == 1
    assert seen[0].local_id == "r1"
    assert seen[0].status == "uncertain"
    assert "needs review" in seen[0].error
    assert reports and "1 saved jobs; 1 need review" in reports[0][1]


def test_stored_job_conversion_maps_states(fake_bpy):
    from oikodome.blender import job_recovery
    from oikodome.core.jobs.store import JobState

    def _stored(operation, state):
        return SimpleNamespace(
            intent=SimpleNamespace(request_id="req", operation=operation),
            state=state,
            claimed_at="2026-10-26T12:00:00.000Z",
        )

    model_view = job_recovery.stored_job_to_view(_stored("model", JobState.SUCCEEDED), "m")
    assert model_view.lane == "blockout"
    assert model_view.status == "succeeded"
    assert model_view.error is None
    assert model_view.created_at > 0

    failed_view = job_recovery.stored_job_to_view(_stored("prompt", JobState.FAILED), "m")
    assert failed_view.lane == "image"
    assert failed_view.status == "failed"
    assert "Oikodome log" in failed_view.error

    prepared_view = job_recovery.stored_job_to_view(_stored("prompt", JobState.PREPARED), "m")
    assert prepared_view.status == "prepared"
    assert prepared_view.error is None


def test_inspect_saved_jobs_reports_the_real_error(fake_bpy, monkeypatch):
    from oikodome.blender import job_recovery, runtime

    def _boom():
        raise RuntimeError("disk gone")

    monkeypatch.setattr(runtime, "ensure_job_store", _boom)
    reports = []
    op = job_recovery.OIKODOME_OT_inspect_saved_jobs()
    op.report = lambda *args: reports.append(args)

    assert op.execute(SimpleNamespace()) == {"CANCELLED"}
    assert reports and "disk gone" in reports[0][1]
    assert "preserve storage for recovery" not in reports[0][1]


def test_blockout_done_label_after_a_build(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    plan = '[{"name": "Tree"}]'
    scene = SimpleNamespace(
        oikodome_blockout=SimpleNamespace(
            plan_json=plan, built_plan_hash=blockout.plan_fingerprint(plan)
        )
    )
    item = SimpleNamespace(phase="DONE", started=0.0)
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setitem(
        sys.modules,
        "bpy.data",
        SimpleNamespace(collections=SimpleNamespace(get=lambda n: object())),
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    assert layout.labels == ["Plan built."]


def test_blockout_done_label_after_a_refine(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    scene = SimpleNamespace(
        oikodome_blockout=SimpleNamespace(
            plan_json='[{"name": "Tree"}, {"name": "Bench"}]',
            built_plan_hash=blockout.plan_fingerprint('[{"name": "Tree"}]'),
        )
    )
    item = SimpleNamespace(phase="DONE", started=0.0)
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setitem(
        sys.modules,
        "bpy.data",
        SimpleNamespace(collections=SimpleNamespace(get=lambda n: object())),
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    assert layout.labels == ["Plan built. Rebuild to update geometry."]


def test_blockout_done_label_before_a_build(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    scene = SimpleNamespace()
    item = SimpleNamespace(phase="DONE", started=0.0)
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setitem(
        sys.modules, "bpy.data", SimpleNamespace(collections=SimpleNamespace(get=lambda n: None))
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    assert layout.labels == ["Plan ready. Build it to update geometry."]


def test_blockout_busy_label_names_the_phase_and_elapsed(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    scene = SimpleNamespace()
    item = SimpleNamespace(phase="POLLING", started=time.monotonic() - 90)
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    layout = _Layout()

    blockout.draw_status(layout, scene)

    assert layout.labels[0].startswith("Model writing plan...")
    assert re.search(r"\(\d+s\)", layout.labels[0]) is not None
    assert ("oikodome.blockout_cancel", "Cancel") in layout.ops


def test_prompt_ready_button_runs_instead_of_approving_blind(fake_bpy, monkeypatch):
    from oikodome.blender import prompt_tools, runtime

    scene = SimpleNamespace()
    item = SimpleNamespace(
        phase="READY",
        cost="0",
        action="GENERATE",
        original_text="seed",
        model_id="model",
        identifier="q1",
    )
    monkeypatch.setattr(
        runtime.state, "prompt_jobs", SimpleNamespace(current=lambda scene, lane: item)
    )
    monkeypatch.setattr(sys.modules["bpy"], "context", SimpleNamespace(scene=scene))
    lane_state = SimpleNamespace(prompt="seed", model_id="model")
    layout = _Layout()

    prompt_tools.draw_prompt_status(layout, lane_state, "image")

    assert ("oikodome.prompt_approve", "Run New prompt") in layout.ops


def test_inspect_saved_jobs_names_the_needing_job(fake_bpy, monkeypatch):
    from oikodome.blender import job_recovery, runtime
    from oikodome.core.jobs.store import JobState

    def _stored(operation, state):
        return SimpleNamespace(
            intent=SimpleNamespace(request_id="r-" + operation, operation=operation),
            state=state,
            claimed_at=None,
        )

    store = SimpleNamespace(
        records=lambda: [_stored("model", JobState.FAILED), _stored("prompt", JobState.SUCCEEDED)]
    )
    monkeypatch.setattr(runtime, "ensure_job_store", lambda: store)
    monkeypatch.setattr(runtime, "local_config", lambda: SimpleNamespace(model="m"))
    monkeypatch.setattr(runtime, "show_job_views", lambda records: None)
    reports = []
    op = job_recovery.OIKODOME_OT_inspect_saved_jobs()
    op.report = lambda *args: reports.append(args)

    assert op.execute(SimpleNamespace()) == {"FINISHED"}
    assert reports and "1 need review: blockout failed" in reports[0][1]


def test_blockout_error_draw_shows_cause_and_fresh_try(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime
    from oikodome.core.jobs.store import JobState

    scene = SimpleNamespace()
    item = SimpleNamespace(
        phase="ERROR",
        error="Plan reply could not be read; see the Oikodome log",
        action="REFINE",
        request_id="r1",
        started=0.0,
    )
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setattr(
        runtime.state,
        "job_store",
        SimpleNamespace(get=lambda rid: SimpleNamespace(state=JobState.FAILED)),
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    joined = " ".join(layout.labels)
    assert "Blockout needs review" in joined
    assert "Plan reply could not be read" in joined
    assert "Run Refine scene again for a fresh try." in joined
    assert ("oikodome.inspect_saved_jobs", "Inspect saved jobs") in layout.ops


def test_blockout_error_draw_uncertain_asks_to_resolve_first(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime
    from oikodome.core.jobs.store import JobState

    scene = SimpleNamespace()
    item = SimpleNamespace(
        phase="ERROR",
        error="Blockout stopped; see the Oikodome log",
        action="REFINE",
        request_id="r1",
        started=0.0,
    )
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setattr(
        runtime.state,
        "job_store",
        SimpleNamespace(get=lambda rid: SimpleNamespace(state=JobState.UNCERTAIN)),
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    joined = " ".join(layout.labels)
    assert "Resolve the saved job in Jobs before running again." in joined
    assert "Run Refine scene again" not in joined


def test_blockout_poll_keeps_the_real_parse_cause(fake_bpy, monkeypatch):
    from oikodome.blender import blockout_jobs
    from oikodome.core.jobs.store import JobState

    jobs = _blockout_jobs()
    jobs.recovery = SimpleNamespace(poll=lambda: None)
    jobs.store = SimpleNamespace(
        get=lambda rid: SimpleNamespace(state=JobState.FAILED, remote_job_id=None)
    )
    jobs.session = SimpleNamespace(
        active=True,
        drain=lambda task: [SimpleNamespace(error=ValueError("not a complete plan"))],
    )
    logged = []
    monkeypatch.setattr(blockout_jobs, "_log_failure", lambda *args, **kwargs: logged.append(args))
    item = blockout_jobs.BlockoutAction(
        "id-1", SimpleNamespace(), "REFINE", (), SimpleNamespace(done=lambda: True)
    )
    item.phase = "READING"
    item.request_id = "r1"
    jobs.actions[item.identifier] = item

    jobs.poll()

    assert item.phase == "ERROR"
    assert item.error == "Plan reply could not be read; see the Oikodome log"
    assert logged and logged[0][0] == "READING" and logged[0][1] == "r1"


def test_failing_job_rows_show_only_errored_finished_rows(fake_bpy):
    from oikodome.blender import panels

    rows = [
        SimpleNamespace(is_terminal=True, error="Failed on the endpoint"),
        SimpleNamespace(is_terminal=True, error=None),
        SimpleNamespace(is_terminal=False, error="Submission needs review"),
    ]

    assert panels.failing_job_rows(rows) == [rows[0]]


def test_blockout_binding_carries_orientation(fake_bpy):
    from oikodome.blender import blockout_jobs

    scene = SimpleNamespace(
        oikodome_blockout=SimpleNamespace(
            prompt="a courtyard",
            refine="",
            scene_type="exterior",
            scale="human",
            plan_json="[]",
            orientation="north wall at +Y",
        )
    )

    assert blockout_jobs.binding(scene) == (
        "a courtyard",
        "",
        "exterior",
        "human",
        "[]",
        "north wall at +Y",
    )


def test_prompt_camera_action_maps_to_camera_language_mode(fake_bpy, monkeypatch):
    from oikodome.blender import prompt_jobs

    jobs = _prompt_jobs()
    jobs._online = lambda: True
    captured = {}

    def _quote_prompt(parameters, origin=None):
        captured["parameters"] = parameters
        return SimpleNamespace()

    jobs.session = SimpleNamespace(
        active=True,
        capture=lambda scene: SimpleNamespace(),
        quote_prompt=_quote_prompt,
    )
    monkeypatch.setattr(sys.modules["bpy"], "context", SimpleNamespace(scene=SimpleNamespace()))
    scene = SimpleNamespace(
        oikodome=SimpleNamespace(
            lane_state=lambda lane: SimpleNamespace(prompt="Shot 1, frames 1-48", model_id="")
        )
    )

    item = jobs.quote(scene, "image", "CAMERA")

    assert captured["parameters"]["mode"] == "camera-language"
    assert item.action == "CAMERA"
    assert prompt_jobs.LABELS["CAMERA"] == "Camera language"


def _polled_blockout_item(monkeypatch, record):
    from oikodome.blender import blockout_jobs

    jobs = _blockout_jobs()
    jobs.recovery = SimpleNamespace(poll=lambda: None)
    jobs.store = SimpleNamespace(get=lambda rid: record)
    jobs.session = SimpleNamespace(
        active=True,
        drain=lambda task: [SimpleNamespace(error=None)],
    )
    logged = []
    monkeypatch.setattr(blockout_jobs, "_log_failure", lambda *args, **kwargs: logged.append(args))
    item = blockout_jobs.BlockoutAction(
        "id-1", SimpleNamespace(), "REFINE", (), SimpleNamespace(done=lambda: True)
    )
    item.phase = "POLLING"
    item.request_id = "r1"
    jobs.actions[item.identifier] = item

    jobs.poll()
    return item, logged


def test_blockout_poll_failed_record_names_the_provider_cause(fake_bpy, monkeypatch):
    from oikodome.core.jobs.store import JobState

    record = SimpleNamespace(state=JobState.FAILED, error="endpoint refused the model")
    item, logged = _polled_blockout_item(monkeypatch, record)

    assert item.phase == "ERROR"
    assert item.error == "endpoint refused the model"
    assert logged and logged[0][0] == "POLLING" and logged[0][1] == "r1"


def test_blockout_poll_failed_record_without_a_cause_points_at_the_log(fake_bpy, monkeypatch):
    from oikodome.core.jobs.store import JobState

    record = SimpleNamespace(state=JobState.FAILED)
    item, _logged = _polled_blockout_item(monkeypatch, record)

    assert item.phase == "ERROR"
    assert item.error == "Failed on the endpoint; open the Oikodome log from Jobs for the cause"


def test_blockout_poll_uncertain_record_keeps_the_guard_text(fake_bpy, monkeypatch):
    from oikodome.core.jobs.store import JobState

    record = SimpleNamespace(state=JobState.UNCERTAIN)
    item, _logged = _polled_blockout_item(monkeypatch, record)

    assert item.phase == "ERROR"
    assert item.error == "Inspect the saved Blockout job; do not repeat an uncertain submission"


def test_failing_job_rows_expire_after_an_hour(fake_bpy):
    from oikodome.blender import panels

    now = time.time()
    rows = [
        SimpleNamespace(is_terminal=True, error="fresh failure", created_at=now),
        SimpleNamespace(is_terminal=True, error="old failure", created_at=now - 3601),
        SimpleNamespace(is_terminal=True, error="unknown age"),
    ]

    assert panels.failing_job_rows(rows) == [rows[0], rows[2]]


def test_stored_job_conversion_prefers_the_stored_cause(fake_bpy):
    from oikodome.blender import job_recovery
    from oikodome.core.jobs.store import JobState

    stored = SimpleNamespace(
        intent=SimpleNamespace(request_id="req", operation="prompt"),
        state=JobState.FAILED,
        claimed_at="2026-10-26T12:00:00.000Z",
        error="endpoint refused the model",
    )

    view = job_recovery.stored_job_to_view(stored, "m")
    assert view.status == "failed"
    assert view.error == "endpoint refused the model"


def test_blockout_error_draw_hints_at_local_for_a_public_endpoint(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    scene = SimpleNamespace()
    item = SimpleNamespace(
        phase="ERROR",
        error="endpoint refused the model",
        action="DESIGN",
        request_id="",
        started=0.0,
    )
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setattr(runtime.state, "job_store", None)
    monkeypatch.setattr(
        runtime, "local_config", lambda: SimpleNamespace(base_url="https://api.openai.com/v1")
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    joined = " ".join(layout.labels)
    assert "Try the local setup instead." in joined


def test_blockout_error_draw_skips_the_hint_for_a_local_endpoint(fake_bpy, monkeypatch):
    from oikodome.blender import blockout, runtime

    scene = SimpleNamespace()
    item = SimpleNamespace(
        phase="ERROR",
        error="endpoint refused the model",
        action="DESIGN",
        request_id="",
        started=0.0,
    )
    monkeypatch.setattr(runtime.state, "blockout_jobs", SimpleNamespace(current=lambda s: item))
    monkeypatch.setattr(runtime.state, "job_store", None)
    monkeypatch.setattr(
        runtime, "local_config", lambda: SimpleNamespace(base_url="http://127.0.0.1:11234/v1")
    )
    layout = _Layout()

    blockout.draw_status(layout, scene)

    joined = " ".join(layout.labels)
    assert "Try the local setup instead." not in joined
    assert "Run Design scene again for a fresh try." in joined


def test_image_next_step_hints_at_local_for_a_public_endpoint(fake_bpy, monkeypatch):
    from oikodome.blender import image_tools, runtime

    monkeypatch.setattr(runtime.state, "job_store", None)
    item = SimpleNamespace(request_id="")

    assert image_tools._image_next_step(item, "https://api.openai.com/v1").endswith(
        "Try the local setup instead."
    )
    assert "Try the local setup" not in image_tools._image_next_step(item, "http://127.0.0.1:7860")
    assert "Try the local setup" not in image_tools._image_next_step(item)
