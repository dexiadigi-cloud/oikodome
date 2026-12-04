# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Panel job drivers advance on the pump.

Regression coverage for M5 Finding 3: the GUI pump's
process_pending must poll the Blockout and Prompt Spark drivers,
not only the MCP jobs and the blockout recovery - otherwise a
panel quote starts and strands in QUOTING forever in a real UI.
"""

import sys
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


class _Driver:
    """A job driver that records its polls; carries a recovery driver like BlockoutJobs."""

    def __init__(self, name, calls):
        self.calls = calls
        self.name = name
        self.recovery = SimpleNamespace(poll=lambda: calls.append(f"{name}.recovery"))

    def poll(self):
        self.calls.append(self.name)


def test_process_pending_polls_the_panel_drivers(fake_bpy, monkeypatch):
    from oikodome.blender import mcp_service, runtime

    monkeypatch.setattr(runtime, "sync_catalog_context", lambda: None)
    calls = []
    monkeypatch.setattr(runtime.state, "mcp_jobs", _Driver("mcp", calls))
    monkeypatch.setattr(runtime.state, "blockout_jobs", _Driver("blockout", calls))
    monkeypatch.setattr(runtime.state, "prompt_jobs", _Driver("prompt", calls))
    monkeypatch.setattr(runtime.state, "mcp", None)

    mcp_service.process_pending()

    assert calls == ["mcp", "blockout", "prompt", "blockout.recovery"]


def test_process_pending_tolerates_no_drivers(fake_bpy, monkeypatch):
    from oikodome.blender import mcp_service, runtime

    monkeypatch.setattr(runtime, "sync_catalog_context", lambda: None)
    monkeypatch.setattr(runtime.state, "mcp_jobs", None)
    monkeypatch.setattr(runtime.state, "blockout_jobs", None)
    monkeypatch.setattr(runtime.state, "prompt_jobs", None)
    monkeypatch.setattr(runtime.state, "mcp", None)

    mcp_service.process_pending()
