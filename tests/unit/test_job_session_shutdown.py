# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shutdown keeps a session while its upload-capture cleanup fails.

Regression coverage for consolidated review item 6: `_cleanup_upload_capture`
retains a capture after `temporary.cleanup()` raises `OSError`, but
shutdown discarded the session anyway when film cleanup was clear, so the
periodic reaper lost the session that owned the pending retry and the
private temporary capture files could remain after retirement. Shutdown now
keeps the session registered while `_upload_captures` is nonempty and the
reaper retries it after a bounded delay.
"""

import sys
import time
import types
from types import SimpleNamespace

import pytest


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


class _FailingCapture:
    """A private capture whose cleanup keeps failing, e.g. a locked file."""

    def __init__(self):
        self.attempts = 0

    def cleanup(self):
        self.attempts += 1
        raise OSError("locked")


class _WorkingCapture:
    def __init__(self):
        self.attempts = 0

    def cleanup(self):
        self.attempts += 1


def _stub_session(module, monkeypatch, *, film_pending=False, captures=None):
    """A JobSession built without threads, workers or a coordinator.

    Only the shutdown path runs: deactivate, the export/worker stops and
    the film commands are stubs, while `_cleanup_upload_capture` and the
    retention decision are the real code under test.
    """
    session = module.JobSession.__new__(module.JobSession)
    session._active = True
    session._previews = None
    session._exports = SimpleNamespace(deactivate=lambda: None, shutdown=lambda: None, stopped=True)
    session._workers = SimpleNamespace(deactivate=lambda: None, shutdown=lambda: None, stopped=True)
    session._pending = []
    session._cloud_reads = {}
    session._workflow_reads = {}
    session._asset_reads = set()
    session._issued = {}
    session._world_receipts = {}
    session._image_receipts = {}
    session._media_receipts = {}
    session._model_receipts = {}
    session._material_receipts = {}
    session._film_review_receipts = {}
    for name in (
        "film_shots",
        "film_timeline",
        "film_capture",
        "film_review",
        "film_export",
        "film_case_study",
    ):
        setattr(session, name, SimpleNamespace(close=lambda: None))
    session._coordinator = SimpleNamespace(film_review_cleanup_pending=film_pending)
    session._upload_captures = dict(captures or {})
    session._film_cleanup_retry_at = 0.0
    session._upload_cleanup_retry_at = 0.0
    monkeypatch.setattr(
        module.JobSession, "deactivate", lambda self: setattr(self, "_active", False)
    )
    monkeypatch.setattr(module, "_sessions", {session})
    return session


@pytest.fixture
def session_module(fake_bpy):
    from oikodome.blender import job_session

    return job_session


def test_shutdown_keeps_session_while_upload_cleanup_fails(session_module, monkeypatch):
    module = session_module
    capture = _FailingCapture()
    session = _stub_session(module, monkeypatch, captures={"task-1": capture})
    before = time.monotonic()
    session.shutdown()
    assert session in module._sessions
    assert session._upload_captures == {"task-1": capture}
    assert capture.attempts == 1
    assert before < session._upload_cleanup_retry_at <= time.monotonic() + 5.0


def test_shutdown_discards_session_once_upload_cleanup_succeeds(session_module, monkeypatch):
    module = session_module
    capture = _WorkingCapture()
    session = _stub_session(module, monkeypatch, captures={"task-1": capture})
    session.shutdown()
    assert session not in module._sessions
    assert session._upload_captures == {}
    assert capture.attempts == 1


def test_shutdown_retries_a_failed_capture_then_discards(session_module, monkeypatch):
    module = session_module
    failing = _FailingCapture()
    task = object()
    session = _stub_session(module, monkeypatch, captures={task: failing})
    session.shutdown()
    assert session in module._sessions
    working = _WorkingCapture()
    session._upload_captures[task] = working
    session.shutdown()
    assert session not in module._sessions
    assert session._upload_captures == {}
    assert working.attempts == 1


def test_retained_after_shutdown_sets_only_the_needed_retry(session_module, monkeypatch):
    module = session_module
    film_only = _stub_session(module, monkeypatch, film_pending=True)
    assert film_only._retained_after_shutdown() is True
    assert film_only._film_cleanup_retry_at > 0.0
    assert film_only._upload_cleanup_retry_at == 0.0
    upload_only = _stub_session(module, monkeypatch, captures={"task-1": _FailingCapture()})
    assert upload_only._retained_after_shutdown() is True
    assert upload_only._upload_cleanup_retry_at > 0.0
    assert upload_only._film_cleanup_retry_at == 0.0
    clear = _stub_session(module, monkeypatch)
    assert clear._retained_after_shutdown() is False
    assert clear._film_cleanup_retry_at == 0.0
    assert clear._upload_cleanup_retry_at == 0.0


class _ReaperSession:
    """A retired session stand-in for `_reap_inactive` (hashable, unlike SimpleNamespace)."""

    def __init__(self, *, upload_retry_at):
        self.calls = []
        self._active = False
        self._film_cleanup_retry_at = 0.0
        self._upload_cleanup_retry_at = upload_retry_at
        self._pending = []
        self._workers = SimpleNamespace(previews_idle=True)

    def prune_missing_scenes(self):
        return None

    def service_previews(self):
        return False

    def shutdown(self):
        self.calls.append("shutdown")


def _reaper_session(monkeypatch, module, *, upload_retry_at):
    session = _ReaperSession(upload_retry_at=upload_retry_at)
    monkeypatch.setattr(module, "_sessions", {session})
    return session


def test_reaper_waits_for_the_upload_cleanup_retry_delay(session_module, monkeypatch):
    module = session_module
    session = _reaper_session(monkeypatch, module, upload_retry_at=time.monotonic() + 100.0)
    module._reap_inactive()
    assert session.calls == []


def test_reaper_retries_shutdown_after_the_upload_delay(session_module, monkeypatch):
    module = session_module
    session = _reaper_session(monkeypatch, module, upload_retry_at=0.0)
    module._reap_inactive()
    assert session.calls == ["shutdown"]
