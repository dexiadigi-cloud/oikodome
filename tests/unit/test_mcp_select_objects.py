# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""select_objects resolves names against the current view layer only.

Runnable companion to the Blender test in tests/blender/test_mcp_tools.py
for consolidated review item 7: selection used to report objects from
bpy.data.objects, so an object outside the current view layer was
reported as selected although it never passed through the selection
loop. No Blender binary is needed here: a hand-built fake bpy stands
in for the view layer, the scene objects and the data blocks.
"""

import sys
import types
from types import SimpleNamespace

import pytest

_TOOLS = None


class _FakeObject:
    def __init__(self, name):
        self.name = name
        self._selected = False

    def select_set(self, value):
        self._selected = bool(value)

    def select_get(self, view_layer=None):
        return self._selected


class _FakeLayerObjects(list):
    """A list of layer objects with a settable active object."""

    def __init__(self, items):
        super().__init__(items)
        self.active = None


class _FakeViewLayer:
    def __init__(self, objects):
        self.objects = _FakeLayerObjects(objects)

    def update(self):
        return None


class _FakeData:
    def __init__(self, objects):
        self.objects = {obj.name: obj for obj in objects}

    def keys(self):
        return self.objects.keys()


def _tools(monkeypatch):
    crate = _FakeObject("Crate")
    outside = _FakeObject("Outside")
    layer = _FakeViewLayer([crate])
    context = SimpleNamespace(view_layer=layer, window=None, screen=None, window_manager=None)
    bpy = types.ModuleType("bpy")
    bpy.context = context
    bpy.data = _FakeData([crate, outside])
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda func: func
    app = types.ModuleType("bpy.app")
    app.handlers = handlers
    for name, module in (
        ("bpy", bpy),
        ("bpy.app", app),
        ("bpy.app.handlers", handlers),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    # One import, rebound per test: the modules read bpy through their
    # own globals, so each test's fake replaces the previous one.
    global _TOOLS
    if _TOOLS is None:
        from oikodome.mcp import tools_blender

        _TOOLS = tools_blender
    _TOOLS.bpy = bpy
    from oikodome.blender import file_state

    file_state.bpy = bpy
    return _TOOLS, crate, outside, layer


@pytest.fixture
def tools(monkeypatch):
    return _tools(monkeypatch)


def test_outside_layer_object_is_reported_missing_not_selected(tools):
    module, crate, outside, layer = tools
    layer.objects.active = crate
    result = module.select_objects({"names": ["Crate", "Outside", "Missing"]})
    assert result == {"selected": ["Crate"], "missing": ["Missing", "Outside"]}
    assert crate.select_get() is True
    assert outside.select_get() is False
    assert layer.objects.active is crate


def test_selecting_only_an_outside_layer_object_selects_nothing(tools):
    module, crate, outside, layer = tools
    layer.objects.active = crate
    crate.select_set(True)
    result = module.select_objects({"names": ["Outside"]})
    assert result == {"selected": [], "missing": ["Outside"]}
    assert crate.select_get() is False
    assert outside.select_get() is False
