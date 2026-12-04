# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image driver: binding, staging, gating, cancel and approve checks."""

import sys
import types
from types import SimpleNamespace

import pytest

from oikodome.core.api.errors import OikodomeError

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 10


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


def _slot(source="FILE", path="", staged_name=""):
    return SimpleNamespace(
        source=source,
        path=path,
        saved_request_id="",
        saved_asset_id="",
        staged_name=staged_name,
    )


def _scene(**overrides):
    props = SimpleNamespace(
        backend="DRAWTHINGS",
        drawthings_endpoint="http://127.0.0.1:7860",
        images_api_endpoint="https://api.openai.com",
        model="",
        prompt="a courtyard at dusk",
        negative_prompt="",
        width=1024,
        height=1024,
        steps=30,
        cfg=7.0,
        sampler="",
        seed=-1,
        count=1,
        denoising=0.7,
        references=[],
    )
    props.__dict__.update(overrides)
    return SimpleNamespace(oikodome_image=props)


def _jobs(monkeypatch, tmp_path, online=True):
    from oikodome.blender import image_jobs

    monkeypatch.setattr(image_jobs, "_staging_dir", lambda: tmp_path)
    jobs = image_jobs.ImageJobs.__new__(image_jobs.ImageJobs)
    jobs.session = SimpleNamespace(active=True)
    jobs.store = SimpleNamespace(get=lambda request_id: None)
    jobs._online = lambda: online
    jobs.actions = {}
    return jobs


def test_binding_reflects_props_and_excludes_staged_name(fake_bpy):
    from oikodome.blender import image_jobs

    scene = _scene(references=[_slot(staged_name="ref-secret.png")])

    snapshot = image_jobs.binding(scene)

    assert snapshot[4] == "a courtyard at dusk"
    assert snapshot[14] == (("FILE", "", "", ""),)
    assert "ref-secret.png" not in str(snapshot)


def test_quote_rejects_an_empty_prompt(fake_bpy, tmp_path, monkeypatch):

    jobs = _jobs(monkeypatch, tmp_path)
    scene = _scene(prompt="   ")

    with pytest.raises(OikodomeError, match="Describe the image"):
        jobs.quote(scene)


def test_drawthings_rejects_two_references(fake_bpy, tmp_path, monkeypatch):

    jobs = _jobs(monkeypatch, tmp_path)
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(PNG)
    second.write_bytes(PNG)
    scene = _scene(references=[_slot(path=str(first)), _slot(path=str(second))])

    with pytest.raises(OikodomeError, match="Draw Things takes one reference"):
        jobs.quote(scene)


def test_file_reference_is_staged_and_named_in_the_payload(fake_bpy, tmp_path, monkeypatch):

    jobs = _jobs(monkeypatch, tmp_path)
    source = tmp_path / "source.png"
    source.write_bytes(PNG)
    seen = {}

    def fake_quote(parameters, origin=None):
        seen.update(parameters)
        return SimpleNamespace(done=lambda: False)

    jobs.session.capture = lambda scene: SimpleNamespace()
    jobs.session.quote_image = fake_quote
    scene = _scene(references=[_slot(path=str(source))])

    jobs.quote(scene)

    staged = seen["initImages"]
    assert len(staged) == 1
    assert (tmp_path / staged[0]).read_bytes() == PNG
    assert seen["backend"] == "drawthings"
    assert seen["baseUrl"] == "http://127.0.0.1:7860"


def test_local_endpoint_bypasses_the_online_gate(fake_bpy, tmp_path, monkeypatch):

    jobs = _jobs(monkeypatch, tmp_path, online=False)
    jobs.session.capture = lambda scene: SimpleNamespace()
    jobs.session.quote_image = lambda parameters, origin=None: SimpleNamespace(done=lambda: False)

    item = jobs.quote(_scene())

    assert item.phase == "QUOTING"


def test_public_endpoint_respects_the_online_gate(fake_bpy, tmp_path, monkeypatch):

    jobs = _jobs(monkeypatch, tmp_path, online=False)
    scene = _scene(backend="IMAGES_API", prompt="a courtyard at dusk")

    with pytest.raises(OikodomeError, match="Allow Online Access"):
        jobs.quote(scene)


def test_cancel_stops_waiting_without_claiming_nothing_was_sent(fake_bpy, tmp_path, monkeypatch):
    from oikodome.blender import image_jobs

    jobs = _jobs(monkeypatch, tmp_path)
    item = image_jobs.ImageAction("id-1", _scene(), (), SimpleNamespace(done=lambda: False))
    item.phase = "POLLING"
    jobs.actions[item.identifier] = item

    jobs.cancel(item.scene)

    assert item.phase == "ERROR"
    assert item.error == image_jobs.USER_CANCELED
    assert item.task is None


def test_approve_rejects_changed_inputs(fake_bpy, tmp_path, monkeypatch):
    from oikodome.blender import image_jobs

    jobs = _jobs(monkeypatch, tmp_path)
    scene = _scene()
    sys.modules["bpy.data"].scenes = (scene,)
    item = image_jobs.ImageAction("id-1", scene, image_jobs.binding(scene), None)
    item.phase = "READY"
    item.cost = "0"
    item.quote = SimpleNamespace(
        estimate=SimpleNamespace(operation="image", target_id="t", payload={})
    )
    jobs.actions[item.identifier] = item
    scene.oikodome_image.prompt = "a different courtyard"

    with pytest.raises(OikodomeError, match="inputs or scene changed"):
        jobs.approve(item.identifier, scene, approved_cost="0")


def _polled_image_item(monkeypatch, tmp_path, record):
    from oikodome.blender import image_jobs

    jobs = _jobs(monkeypatch, tmp_path)
    jobs.store = SimpleNamespace(get=lambda request_id: record)
    jobs.session = SimpleNamespace(
        active=True,
        drain=lambda task: [SimpleNamespace(error=None)],
    )
    logged = []
    monkeypatch.setattr(image_jobs, "_log_failure", lambda *args, **kwargs: logged.append(args))
    item = image_jobs.ImageAction("id-1", SimpleNamespace(), (), SimpleNamespace(done=lambda: True))
    item.phase = "POLLING"
    item.request_id = "r1"
    jobs.actions[item.identifier] = item

    jobs.poll()
    return item, logged


def test_image_poll_failed_record_names_the_provider_cause(fake_bpy, monkeypatch, tmp_path):
    from oikodome.core.jobs.store import JobState

    record = SimpleNamespace(state=JobState.FAILED, error="endpoint refused the model")
    item, logged = _polled_image_item(monkeypatch, tmp_path, record)

    assert item.phase == "ERROR"
    assert item.error == "endpoint refused the model"
    assert logged and logged[0][0] == "POLLING" and logged[0][1] == "r1"


def test_image_poll_uncertain_record_keeps_the_guard_text(fake_bpy, monkeypatch, tmp_path):
    from oikodome.core.jobs.store import JobState

    record = SimpleNamespace(state=JobState.UNCERTAIN)
    item, _logged = _polled_image_item(monkeypatch, tmp_path, record)

    assert item.phase == "ERROR"
    assert item.error == "Inspect the saved image job; do not repeat an uncertain submission"
