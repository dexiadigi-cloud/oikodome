# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Panel failures stay honest instead of being laundered.

Regression coverage for M5 Finding 2: the preferences connection
check must resolve even when the probe fails with an unexpected
exception type (not strand on "Checking the endpoint..." forever),
and a Blockout poll failure must keep the real OikodomeError text
instead of a generic placeholder.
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
    "bpy.ops",
    "bpy.data",
    "bpy.context",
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


class _RaisingClient:
    """An LLMClient stand-in whose models() fails with a fixed exception."""

    error = None
    closed = False

    def __init__(self, config):
        self.config = config

    def models(self):
        raise self.error

    def close(self):
        type(self).closed = True


def _run_connection_check(monkeypatch, runtime, error):
    from oikodome.core.api.llm_client import LLMConfig

    client = type("CheckClient", (_RaisingClient,), {"error": error, "closed": False})
    monkeypatch.setattr(runtime, "LLMClient", client)
    monkeypatch.setattr(
        runtime, "local_config", lambda: LLMConfig("http://127.0.0.1:9/v1", "stub-model")
    )
    monkeypatch.setattr(runtime.state, "local_check_status", "")
    monkeypatch.setattr(runtime.state, "local_check_label", "")
    runtime.request_local_connection_check()
    deadline = time.monotonic() + 5.0
    while runtime.state.local_check_status == "pending" and time.monotonic() < deadline:
        time.sleep(0.01)
    return client


def test_connection_check_resolves_on_an_unexpected_error(fake_bpy, monkeypatch):
    from oikodome.blender import runtime

    client = _run_connection_check(monkeypatch, runtime, ValueError("totally unexpected"))

    assert runtime.state.local_check_status == "error"
    assert "totally unexpected" in runtime.state.local_check_label
    assert client.closed is True


def test_connection_check_resolves_on_an_unreachable_endpoint(fake_bpy, monkeypatch):
    from oikodome.blender import runtime
    from oikodome.core.api.llm_client import LLMUnreachable

    _run_connection_check(monkeypatch, runtime, LLMUnreachable())

    assert runtime.state.local_check_status == "error"
    assert "Could not reach http://127.0.0.1:9/v1" in runtime.state.local_check_label


def _poll_with_completion_error(monkeypatch, error):
    from oikodome.blender import blockout_jobs

    jobs = blockout_jobs.BlockoutJobs.__new__(blockout_jobs.BlockoutJobs)
    jobs.session = SimpleNamespace(active=True)
    jobs.recovery = SimpleNamespace(poll=lambda: None)
    item = SimpleNamespace(
        phase="QUOTING",
        task=SimpleNamespace(done=lambda: True),
        request_id=None,
        scene=SimpleNamespace(),
        quote=None,
        cost=None,
        error=None,
    )
    jobs.actions = {"only": item}

    def completion(self, _item):
        raise error

    monkeypatch.setattr(blockout_jobs.BlockoutJobs, "_completion", completion)
    jobs.poll()
    return item


def test_blockout_poll_keeps_the_real_error_text(fake_bpy, monkeypatch):
    from oikodome.core.api.errors import OikodomeError

    item = _poll_with_completion_error(
        monkeypatch, OikodomeError(0, "the endpoint refused the quote, precisely")
    )

    assert item.phase == "ERROR"
    assert item.error == "the endpoint refused the quote, precisely"


def test_blockout_poll_keeps_the_generic_line_for_unknown_errors(fake_bpy, monkeypatch):
    item = _poll_with_completion_error(monkeypatch, RuntimeError("kaput"))

    assert item.phase == "ERROR"
    assert item.error == "Blockout price unavailable or inputs changed; request a new price"
