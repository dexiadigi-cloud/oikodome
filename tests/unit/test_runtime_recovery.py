# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Recovery operators reach the session-owned interface through runtime.

Regression coverage for consolidated review item 2: the recovery
operators used to call runtime functions that did not exist
(`cancel_prepared_job`, `control_model_job`, `link_cloud_job`) and read
`RuntimeState.model_jobs`, which did not exist either, so every recovery
action raised AttributeError before recovering, canceling or linking.
The facades now delegate to the JobSession with the same context and
revision checks, and the startup check (recommendation 14) reports a
missing export before an interrupted job needs recovery.
"""

import ast
import sys
import types
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from oikodome.core.api.errors import OikodomeError
from oikodome.core.jobs.reconcile import CloudCandidate
from oikodome.core.ui import saved_job_actions as sja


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
    "blf",
    "bmesh",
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


class _FakeSession:
    """A recording stand-in for the session-owned recovery commands."""

    def __init__(self):
        self.calls = []
        self.active = True
        self.drain_results = []
        self.deliver_result = None
        self.deliver_error = None

    def _record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))
        return f"{name}-done"

    def cancel_prepared(self, request_id, *, expected_revision):
        return self._record("cancel_prepared", request_id, expected_revision=expected_revision)

    def refresh_remote(self, request_id, *, expected_revision, automatic=False):
        return self._record("refresh_remote", request_id, expected_revision=expected_revision)

    def download_results(self, request_id, *, expected_revision):
        return self._record("download_results", request_id, expected_revision=expected_revision)

    def cancel_remote(self, request_id, *, expected_revision):
        return self._record("cancel_remote", request_id, expected_revision=expected_revision)

    def recover_downloads(self, request_id, *, expected_revision):
        return self._record("recover_downloads", request_id, expected_revision=expected_revision)

    def mark_unconfirmed_reviewed(self, request_id, *, expected_revision):
        return self._record(
            "mark_unconfirmed_reviewed", request_id, expected_revision=expected_revision
        )

    def unconfirmed_candidates(self, request_id, *, expected_revision):
        return self._record(
            "unconfirmed_candidates", request_id, expected_revision=expected_revision
        )

    def link_unconfirmed(self, request_id, *, expected_revision, remote_job_id):
        return self._record(
            "link_unconfirmed",
            request_id,
            expected_revision=expected_revision,
            remote_job_id=remote_job_id,
        )

    def drain(self, task=None):
        self.calls.append(("drain", (task,), {}))
        return self.drain_results

    def deliver(self, completion, callback):
        self.calls.append(("deliver", (completion,), {}))
        if self.deliver_error is not None:
            raise self.deliver_error
        return callback(self.deliver_result, None, None)


@pytest.fixture
def recovery_runtime(fake_bpy, monkeypatch):
    from oikodome.blender import runtime

    session = _FakeSession()
    monkeypatch.setattr(runtime.state, "job_context_id", "ctx")
    monkeypatch.setattr(runtime.state, "job_session", session)
    monkeypatch.setattr(runtime.state, "cloud_lookups", {})
    monkeypatch.setattr(runtime, "ensure_job_session", lambda: session)
    return runtime, session


def test_cancel_prepared_job_delegates_to_the_session(recovery_runtime):
    runtime, session = recovery_runtime
    assert runtime.cancel_prepared_job("ctx", "req-1", 7) == "cancel_prepared-done"
    assert session.calls == [("cancel_prepared", ("req-1",), {"expected_revision": 7})]


def test_recovery_facades_refuse_a_retired_context(recovery_runtime):
    runtime, session = recovery_runtime
    with pytest.raises(OikodomeError, match="context changed"):
        runtime.cancel_prepared_job("old", "req-1", 7)
    with pytest.raises(OikodomeError, match="context changed"):
        runtime.control_model_job("old", "req-1", 7, "cancel")
    with pytest.raises(OikodomeError, match="context changed"):
        runtime.link_cloud_job("old", "req-1", 7, "cloud-1")
    assert session.calls == []


@pytest.mark.parametrize(
    "action, method",
    (
        ("refresh", "refresh_remote"),
        ("resume", "download_results"),
        ("cancel", "cancel_remote"),
        ("recover_download", "recover_downloads"),
        ("mark_reviewed", "mark_unconfirmed_reviewed"),
    ),
)
def test_control_model_job_dispatches_each_supported_action(recovery_runtime, action, method):
    runtime, session = recovery_runtime
    assert runtime.control_model_job("ctx", "req-1", 7, action) == f"{method}-done"
    assert session.calls == [(method, ("req-1",), {"expected_revision": 7})]


@pytest.mark.parametrize("action", ("stop_download", "retry_receipt", "read_prompt_text"))
def test_control_model_job_refuses_actions_without_a_session_command(recovery_runtime, action):
    runtime, session = recovery_runtime
    with pytest.raises(OikodomeError, match="not available"):
        runtime.control_model_job("ctx", "req-1", 7, action)
    assert session.calls == []


def test_control_model_job_find_cloud_job_records_the_lookup(recovery_runtime):
    runtime, session = recovery_runtime
    task = runtime.control_model_job("ctx", "req-1", 7, "find_cloud_job")
    assert task == "unconfirmed_candidates-done"
    assert runtime.state.cloud_lookups["req-1"] == {
        "revision": 7,
        "task": "unconfirmed_candidates-done",
        "candidates": (),
    }


def test_link_cloud_job_delegates_to_the_session(recovery_runtime):
    runtime, session = recovery_runtime
    assert runtime.link_cloud_job("ctx", "req-1", 7, "cloud-1") == "link_unconfirmed-done"
    assert session.calls == [
        (
            "link_unconfirmed",
            ("req-1",),
            {"expected_revision": 7, "remote_job_id": "cloud-1"},
        )
    ]


def test_cloud_lookup_reports_nothing_without_a_lookup(recovery_runtime):
    runtime, _session = recovery_runtime
    assert runtime.cloud_lookup("req-1") == (None, ())


def test_cloud_lookup_waits_for_an_unfinished_listing(recovery_runtime):
    runtime, session = recovery_runtime
    runtime.control_model_job("ctx", "req-1", 7, "find_cloud_job")
    session.drain_results = []
    assert runtime.cloud_lookup("req-1") == (7, ())
    # The listing is still pending; a second read waits again.
    assert runtime.state.cloud_lookups["req-1"]["task"] == "unconfirmed_candidates-done"


def test_cloud_lookup_drains_a_finished_listing_once(recovery_runtime):
    runtime, session = recovery_runtime
    runtime.control_model_job("ctx", "req-1", 7, "find_cloud_job")
    candidate = CloudCandidate(
        job_id="cloud-1",
        job_type="model",
        status="succeeded",
        created_at="2026-12-09T00:00:00Z",
        seconds_after_claim=12.0,
    )
    session.drain_results = [object()]
    session.deliver_result = SimpleNamespace(candidates=(candidate,))
    assert runtime.cloud_lookup("req-1") == (7, (asdict(candidate),))
    drains = [call for call in session.calls if call[0] == "drain"]
    assert len(drains) == 1
    assert runtime.cloud_lookup("req-1") == (7, (asdict(candidate),))
    assert [call for call in session.calls if call[0] == "drain"] == drains


def test_cloud_lookup_drops_a_failed_listing(recovery_runtime):
    runtime, session = recovery_runtime
    runtime.control_model_job("ctx", "req-1", 7, "find_cloud_job")
    session.drain_results = [object()]
    session.deliver_error = RuntimeError("listing failed")
    assert runtime.cloud_lookup("req-1") == (None, ())
    assert "req-1" not in runtime.state.cloud_lookups


def test_cloud_lookup_drops_a_lookup_whose_session_retired(recovery_runtime):
    runtime, session = recovery_runtime
    runtime.control_model_job("ctx", "req-1", 7, "find_cloud_job")
    session.active = False
    assert runtime.cloud_lookup("req-1") == (None, ())
    assert "req-1" not in runtime.state.cloud_lookups


def test_recovery_actions_offer_only_supported_commands():
    assert set(sja.RECOVERY_ACTIONS) == {
        "refresh",
        "resume",
        "cancel",
        "cancel_prepared",
        "recover_download",
        "mark_reviewed",
        "find_cloud_job",
    }


def test_check_recovery_interface_passes_on_the_real_module(recovery_runtime):
    runtime, _session = recovery_runtime
    assert runtime.check_recovery_interface() == ()


def test_check_recovery_interface_reports_a_missing_export(recovery_runtime, monkeypatch):
    runtime, _session = recovery_runtime
    monkeypatch.delattr(runtime, "cancel_prepared_job")
    assert runtime.check_recovery_interface() == ("cancel_prepared_job",)


def test_check_recovery_interface_reports_a_missing_state_field(recovery_runtime, monkeypatch):
    runtime, _session = recovery_runtime
    monkeypatch.delattr(runtime.state, "cloud_lookups")
    assert runtime.check_recovery_interface() == ("cloud_lookups",)


def test_blender_modules_only_reference_runtime_exports_that_exist():
    """Every runtime.<name> reference in the Blender package resolves.

    The saved-result application operators once called eleven runtime
    functions that did not exist; registered but unreachable from the
    panel, they would have raised AttributeError only if invoked. They
    were retired in 0.14.3; this scan keeps the failure class closed.
    """
    root = Path(__file__).resolve().parents[2]
    defined = set()
    for node in ast.parse((root / "oikodome/blender/runtime.py").read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            defined.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            defined.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            defined.update(a.asname or a.name.split(".")[0] for a in node.names)
    missing = {}
    for path in sorted((root / "oikodome/blender").rglob("*.py")):
        if path.name == "runtime.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "runtime"
                and node.attr not in defined
            ):
                missing.setdefault(node.attr, []).append(path.name)
    assert missing == {}


def test_workflow_steps_has_no_projection_without_views(fake_bpy):
    from oikodome.blender import job_recovery

    assert job_recovery.workflow_steps(SimpleNamespace(kind="workflow", local_id="req-1")) is None


def test_link_candidates_reads_the_stored_lookup(fake_bpy, monkeypatch):
    from oikodome.blender import job_recovery, runtime

    monkeypatch.setattr(runtime.state, "cloud_lookups", {})
    assert job_recovery.link_candidates("req-1") == ()
    runtime.state.cloud_lookups["req-1"] = {
        "revision": 7,
        "task": None,
        "candidates": ({"job_id": "cloud-1"},),
    }
    assert job_recovery.link_candidates("req-1") == ({"job_id": "cloud-1"},)
