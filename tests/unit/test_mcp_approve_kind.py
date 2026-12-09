# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Approval submits only the quote kind its tool names.

Regression coverage for consolidated review item 5: approve_blockout
and approve_prompt both called McpJobs.approve with no kind check,
although McpAction.kind distinguishes blockout from prompt, so a
ready prompt quote passed to approve_blockout submitted a prompt job.
"""

import sys
import types
from types import SimpleNamespace

import pytest

from oikodome.core.api.errors import OikodomeError

# The driver imports bpy, so it is imported lazily once the fake_bpy
# fixture has stubbed Blender out, mirroring test_panel_polling.py.
_JOBS = None


def _jobs():
    global _JOBS
    if _JOBS is None:
        from oikodome.blender import mcp_jobs

        _JOBS = mcp_jobs
    return _JOBS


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


class FakeSession:
    """A session that records prepare and submit calls instead of spending."""

    def __init__(self):
        self.active = True
        self.prepared = []
        self.submitted = []

    def quote_expired(self, quote):
        return False

    def prepare_quote(self, quote):
        self.prepared.append(quote)
        return SimpleNamespace(intent=SimpleNamespace(request_id="req-1"))

    def submit(self, prepared, *, operation, target_id, payload):
        self.submitted.append((prepared, operation, target_id, payload))
        return SimpleNamespace(result=None)


def _quote():
    return SimpleNamespace(estimate=SimpleNamespace(operation="op", target_id="target", payload={}))


def _ready(identifier, quote, kind, scene=None):
    action = "DESIGN" if kind == "blockout" else "GENERATE"
    return _jobs().McpAction(
        identifier, kind, action, scene, (), phase="READY", quote=quote, cost="0"
    )


def _driver(session, items):
    jobs = _jobs().McpJobs(session, store=None)
    for item in items:
        jobs.actions[item.identifier] = item
    return jobs


def test_approve_rejects_the_other_kind_without_submitting(fake_bpy):
    session = FakeSession()
    blockout = _ready("blockout-quote", _quote(), "blockout")
    prompt = _ready("prompt-quote", _quote(), "prompt")
    jobs = _driver(session, [blockout, prompt])
    other = "prompt" if blockout.kind == "blockout" else "blockout"
    with pytest.raises(OikodomeError, match=f"not a {other} request"):
        jobs.approve("blockout-quote", approved_cost="0", expected_kind=other)
    with pytest.raises(OikodomeError, match="not a blockout request"):
        jobs.approve("prompt-quote", approved_cost="0", expected_kind="blockout")
    assert session.prepared == [] and session.submitted == []
    assert blockout.phase == "READY" and prompt.phase == "READY"
    assert blockout.request_id == "" and prompt.request_id == ""


@pytest.mark.parametrize("kind", ["blockout", "prompt"])
def test_approve_submits_the_matching_kind(fake_bpy, monkeypatch, kind):
    session = FakeSession()
    scene = object()
    monkeypatch.setattr(sys.modules["bpy"].data, "scenes", [scene])
    item = _ready("quote", _quote(), kind, scene=scene)
    jobs = _driver(session, [item])
    approved = jobs.approve("quote", approved_cost="0", expected_kind=kind)
    assert approved is item
    assert item.phase == "SUBMITTING" and item.request_id == "req-1"
    assert len(session.prepared) == 1 and len(session.submitted) == 1
