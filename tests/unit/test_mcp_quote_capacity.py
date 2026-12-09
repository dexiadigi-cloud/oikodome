# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Expired MCP quotes retire before capacity is enforced, and a declined
quote can be discarded.

Regression coverage for consolidated review item 3: abandoned READY
quotes occupied the 64-action registry forever, because only terminal
entries were evicted and no tool could drop a declined quote, so after
64 abandoned estimates both Blockout and Prompt Spark refused new work.
"""

import sys
import time
import types

import pytest

from oikodome.core.api.errors import OikodomeError
from oikodome.core.api.llm_client import LLMConfig
from oikodome.core.api.local_adapter import LLM_MODEL_ID, LocalAdapter
from oikodome.core.jobs.coordinator import JobCoordinator
from oikodome.core.jobs.store import JobOrigin, JobScope, JobStore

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
    """A session whose quote validity is driven by the test."""

    def __init__(self, expired=()):
        self.expired = set(expired)
        self.active = True

    def quote_expired(self, quote):
        return quote in self.expired


def _quote():
    return object()


def _driver(expired=(), items=()):
    jobs = _jobs().McpJobs(FakeSession(expired), store=None)
    for item in items:
        jobs.actions[item.identifier] = item
    return jobs


def _ready(identifier, quote, *, phase="READY"):
    return _jobs().McpAction(identifier, "blockout", "DESIGN", None, (), phase=phase, quote=quote)


def test_expired_ready_quotes_retire_before_capacity(fake_bpy):
    quotes = [_quote() for _ in range(_jobs().MAX_ACTIONS)]
    jobs = _driver(
        expired=quotes, items=[_ready(f"q{index}", quote) for index, quote in enumerate(quotes)]
    )
    jobs._check_capacity()
    assert jobs.actions == {}


def test_live_ready_quotes_still_block_capacity(fake_bpy):
    quotes = [_quote() for _ in range(_jobs().MAX_ACTIONS)]
    jobs = _driver(items=[_ready(f"q{index}", quote) for index, quote in enumerate(quotes)])
    with pytest.raises(OikodomeError, match="Finish an existing MCP job action first"):
        jobs._check_capacity()
    assert len(jobs.actions) == _jobs().MAX_ACTIONS


def test_retirement_keeps_live_quotes_and_active_work(fake_bpy):
    live = [_quote() for _ in range(60)]
    expired = [_quote() for _ in range(4)]
    items = [_ready(f"live{index}", quote) for index, quote in enumerate(live)]
    items += [_ready(f"old{index}", quote) for index, quote in enumerate(expired)]
    items.append(_ready("done", _quote(), phase="DONE"))
    items.append(_ready("error", _quote(), phase="ERROR"))
    jobs = _driver(expired=expired, items=items)
    jobs._check_capacity()
    assert sorted(jobs.actions) == sorted(f"live{index}" for index in range(60))


def test_retired_quote_cannot_be_approved(fake_bpy):
    quote = _quote()
    jobs = _driver(
        expired=[quote],
        items=[_ready("q0", quote)]
        + [_ready(f"q{i}", _quote()) for i in range(1, _jobs().MAX_ACTIONS)],
    )
    jobs._check_capacity()
    with pytest.raises(OikodomeError, match="Use a fresh MCP quote"):
        jobs.approve("q0", approved_cost="0", expected_kind="blockout")


def test_discard_removes_a_ready_quote(fake_bpy):
    quote = _quote()
    other = _ready("other", _quote())
    jobs = _driver(items=[_ready("q0", quote), other])
    assert jobs.discard("q0").identifier == "q0"
    assert list(jobs.actions) == ["other"]


def test_discard_rejects_active_and_unknown_quotes(fake_bpy):
    jobs = _driver(items=[_ready("busy", _quote(), phase="SUBMITTING")])
    with pytest.raises(OikodomeError, match="Only an unsubmitted quote can be discarded"):
        jobs.discard("busy")
    assert "busy" in jobs.actions
    with pytest.raises(OikodomeError, match="Use a fresh MCP quote"):
        jobs.discard("missing")


def test_discard_rejects_a_finished_quote(fake_bpy):
    jobs = _driver(items=[_ready("done", _quote(), phase="DONE")])
    with pytest.raises(OikodomeError, match="Only an unsubmitted quote can be discarded"):
        jobs.discard("done")
    assert "done" in jobs.actions


ORIGIN = JobOrigin("file", "scene", "revision", "object")


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def chat(self, system, user, *, thinking=False, max_tokens=None, temperature=None):
        return self.replies.pop(0)

    def close(self):
        pass


def _coordinator(tmp_path, offset, *, filename="jobs.sqlite3"):
    """A coordinator whose clock is real monotonic time plus a test offset."""
    config = LLMConfig("http://127.0.0.1:11234/v1", "fake-model")
    adapter = LocalAdapter(
        config, online=lambda: True, state_dir=tmp_path / "state", client=FakeLLM(["[]"])
    )
    scope = JobScope(adapter.base_url, adapter.account_id, adapter.project_id, adapter.team_id)
    return JobCoordinator(
        adapter,
        JobStore(tmp_path / filename, scope),
        quote_ttl=120.0,
        clock=lambda: time.monotonic() + offset[0],
    )


def _quote_from(coordinator):
    return coordinator.quote_model(LLM_MODEL_ID, {"instruction": "a courtyard"}, origin=ORIGIN)


def test_fresh_quote_is_not_expired(tmp_path):
    coordinator = _coordinator(tmp_path, [0.0])
    assert coordinator.quote_expired(_quote_from(coordinator)) is False


def test_quote_expires_at_the_end_of_its_lifetime(tmp_path):
    offset = [0.0]
    coordinator = _coordinator(tmp_path, offset)
    quote = _quote_from(coordinator)
    issued = quote.estimate.issued_at
    offset[0] = issued + 119.0 - time.monotonic()
    assert coordinator.quote_expired(quote) is False
    offset[0] = issued + 120.0 - time.monotonic()
    assert coordinator.quote_expired(quote) is True


def test_consumed_quote_is_expired(tmp_path):
    coordinator = _coordinator(tmp_path, [0.0])
    quote = _quote_from(coordinator)
    coordinator.prepare_quote(quote)
    assert coordinator.quote_expired(quote) is True


def test_foreign_and_other_context_quotes_are_expired(tmp_path):
    first = _coordinator(tmp_path, [0.0], filename="first.sqlite3")
    second = _coordinator(tmp_path, [0.0], filename="second.sqlite3")
    other = _quote_from(second)
    assert first.quote_expired(other) is True
    assert first.quote_expired(object()) is True
