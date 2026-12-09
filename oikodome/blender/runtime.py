# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Process-wide singletons shared by panels, operators and the pump (main thread only).

One provider exists: the user's own OpenAI-compatible endpoint, resolved
from preferences by core.api.provider_config. The job session runs over
the LocalAdapter; there is no hosted account, catalog or credential.
"""

import logging
import os
import pathlib
import threading
import uuid
from dataclasses import asdict

import bpy

from .. import prefs as prefs_module
from ..core import config
from ..core.api import provider_config
from ..core.api.errors import OikodomeError
from ..core.api.llm_client import LLMClient, LLMError
from ..core.api.local_adapter import ACCOUNT_ID as LOCAL_ACCOUNT_ID
from ..core.api.local_adapter import LocalAdapter
from ..core.jobs.audio_decode import WaveformSpec
from ..core.jobs.audio_player import PlayerSpec
from ..core.jobs.manager import JobManager
from ..core.jobs.records import JobRegistry
from ..core.jobs.store import JobScope, JobStore
from .job_session import JobSession, reap_retired

log = logging.getLogger("oikodome")
PACKAGE = __package__.rsplit(".", 1)[0]  # the extension package, e.g. bl_ext.user_default.oikodome


class RuntimeState:
    def __init__(self):
        self.manager = None
        self.job_store = None
        self.job_session = None
        self.job_context_id = None
        self.prompt_jobs = None
        self.blockout_jobs = None
        self.image_jobs = None
        self.mcp_jobs = None
        # Endpoint selection identity; a change retires the session and
        # store in sync_catalog_context.
        self.selection_id = None
        self.local_check_label = ""
        self.local_check_status = ""
        self.last_message = ""
        self.message_at = 0.0
        self.enum_cache = {}  # key -> list of (id, name, desc) tuples kept alive for EnumProperty
        self.previews = None  # bpy.utils.previews collection, created lazily
        self.jobs_view = []  # JobRecord list shown in the panel (active + recent)
        self.mcp = None
        self.mcp_error = ""
        # Online access the window session's server last followed; None until it starts
        # with the extension, so background Blender starts only its explicit command.
        self.mcp_online = None
        self.mcp_stopped_by_user = False  # Stop MCP server: online access changes keep it off.
        self.cli_handle = None
        # Cloud listings for unconfirmed requests, by request ID: the saved
        # revision, the worker task still listing (or None once drained) and
        # the candidate dicts found, in listing order. The ModelJobs views
        # that used to project candidates are gone; this is their replacement.
        self.cloud_lookups = {}

    SESSION_ATTRS = (
        "mcp",
        "mcp_error",
        "mcp_online",
        "mcp_stopped_by_user",
        "cli_handle",
        "previews",
    )

    def reset(self):
        """Forget jobs and the session; keep process-level services (MCP server, previews)."""
        self.retire_jobs()
        kept = {name: getattr(self, name) for name in self.SESSION_ATTRS}
        self.__init__()
        for name, value in kept.items():
            setattr(self, name, value)
        reap_retired()

    def retire_jobs(self):
        """Stop admissions; the session registry retains in-flight persistence."""
        if self.job_session is not None:
            self.job_session.deactivate()
            self.job_session = None
        self.job_context_id = None
        self.prompt_jobs = None
        self.blockout_jobs = None
        self.image_jobs = None
        self.mcp_jobs = None
        self.cloud_lookups = {}


state = RuntimeState()


def prefs():
    return prefs_module.get_prefs()


def online():
    return bool(getattr(bpy.app, "online_access", True))


def local_config():
    """Resolve the endpoint preferences into an LLMConfig."""
    p = prefs()
    try:
        return provider_config.resolve_config(
            getattr(p, "local_preset", provider_config.DEFAULT_PRESET),
            getattr(p, "local_base_url", ""),
            getattr(p, "local_model", ""),
            getattr(p, "local_api_key", ""),
        )
    except ValueError as error:
        raise OikodomeError(0, str(error)) from None


def selection_id():
    """Identity of the current endpoint selection, for change retirement."""
    p = prefs()
    return (
        getattr(p, "local_preset", ""),
        getattr(p, "local_base_url", ""),
        getattr(p, "local_model", ""),
        getattr(p, "local_api_key", ""),
    )


def provider_online():
    """Online predicate for the text lanes (D3).

    A local-classified endpoint answers True even when Blender's
    Online Access is off; a public endpoint follows the Blender
    setting, and the adapter re-checks it at submit time.
    """
    try:
        config = local_config()
    except OikodomeError:
        return online()
    if provider_config.endpoint_is_local(config.base_url):
        return True
    return online()


def waveform_spec():
    """The owned offline audio decoder, resolved on the main thread; None without one.

    Blender run as a Python module, or a package without a usable executable
    path, cannot start the decoder: audio envelopes then fail explicitly.
    """
    binary = bpy.app.binary_path
    if not binary:
        return None
    try:
        executable = pathlib.Path(binary).resolve()
        worker = pathlib.Path(__file__).with_name("waveform_worker.py").resolve()
        if not executable.is_file() or not worker.is_file():
            return None
        return WaveformSpec(executable, worker)
    except (OSError, ValueError):
        return None


def audio_device():
    """The audio output chosen in Preferences > System > Sound, such as CoreAudio, or ''."""
    try:
        return str(bpy.context.preferences.system.audio_device)
    except (AttributeError, TypeError):
        return ""


def audio_player_spec(device):
    """The owned offline audio player for ``device``, resolved on the main thread; None without one.

    Like the waveform decoder, it needs Blender's executable and the bundled worker.
    """
    binary = bpy.app.binary_path
    if not binary:
        return None
    try:
        executable = pathlib.Path(binary).resolve()
        worker = pathlib.Path(__file__).with_name("audio_player_worker.py").resolve()
        if not executable.is_file() or not worker.is_file():
            return None
        return PlayerSpec(executable, worker, device)
    except (OSError, ValueError):
        return None


def paths():
    state_dir = pathlib.Path(bpy.utils.extension_path_user(PACKAGE, path="state", create=True))
    cache_dir = pathlib.Path(bpy.utils.extension_path_user(PACKAGE, path="cache", create=True))
    p = prefs()
    raw_out = p.output_dir if p and p.output_dir else "~/Downloads/Oikodome"
    output_dir = pathlib.Path(os.path.expanduser(bpy.path.abspath(raw_out)))
    return config.Paths(state_dir=state_dir, cache_dir=cache_dir, output_dir=output_dir)


_MAIN_THREAD = threading.main_thread()


def on_main_thread():
    return threading.current_thread() is _MAIN_THREAD


def ensure_manager():
    p = paths()
    if state.manager is None:
        registry = JobRegistry(p.registry_file).load()
        state.manager = JobManager(registry, p)
    else:
        state.manager.paths = p  # the output folder preference may have changed
    return state.manager


def ensure_job_store():
    """Select durable jobs through the same context used by UI and MCP reads."""
    if state.job_store is None:
        config = local_config()
        scope = JobScope(config.base_url, LOCAL_ACCOUNT_ID, None, None)
        state.job_store = JobStore(paths().state_dir / "local-jobs.sqlite3", scope)
    return state.job_store


def oikodome_log_path():
    """The local Oikodome log file, beside the job store."""
    from ..core.jobs import olog

    return olog.log_path(paths().state_dir)


def ensure_job_session():
    """Select one application-owned job session, independent of open panels."""
    if state.job_session is None:
        store = ensure_job_store()
        adapter = LocalAdapter(
            local_config(), online=online, state_dir=paths().state_dir / "local-provider"
        )
        try:
            # No result root or downloader: local results are text read
            # straight from the adapter's stored previews, never downloaded.
            preview_root = paths().cache_dir / "result-previews"
            try:
                preview_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            except OSError:
                preview_root = None
            session = JobSession(
                adapter,
                store,
                preview_root=preview_root,
                preview_waveform=waveform_spec(),
            )
        except BaseException:
            adapter.close()
            raise
        state.job_session = session
        state.job_context_id = uuid.uuid4().hex
    return state.job_session


def local_job_recovery():
    """Inspect this endpoint's durable jobs; never replay work."""
    session = ensure_job_session()
    return state.job_context_id, session.recovery_plan()


def _check_context(context_id):
    """Refuse a saved-job command from a retired connection."""
    if context_id != state.job_context_id:
        raise OikodomeError(0, "The saved-job context changed; inspect saved jobs again")


def cancel_prepared_job(context_id, request_id, expected_revision):
    """Cancel one prepared local request; sends nothing to Oikodome."""
    _check_context(context_id)
    return ensure_job_session().cancel_prepared(request_id, expected_revision=expected_revision)


# Recovery actions `control_model_job` dispatches, as session method names.
# Actions with no session-owned command (stop a download, retry a receipt,
# read prompt text) are absent on purpose: the recovery operator offers only
# what this table supports, so an unavailable action is never offered.
_CONTROL_ACTIONS = {
    "refresh": "refresh_remote",
    "resume": "download_results",
    "cancel": "cancel_remote",
    "recover_download": "recover_downloads",
    "mark_reviewed": "mark_unconfirmed_reviewed",
}


def control_model_job(context_id, request_id, expected_revision, action):
    """Run one supported recovery action on a saved job; never submits new work.

    `find_cloud_job` queues a read-only cloud listing and records it for
    `cloud_lookup`; the other actions queue or run their session command.
    """
    _check_context(context_id)
    session = ensure_job_session()
    if action == "find_cloud_job":
        task = session.unconfirmed_candidates(request_id, expected_revision=expected_revision)
        state.cloud_lookups[request_id] = {
            "revision": expected_revision,
            "task": task,
            "candidates": (),
        }
        return task
    method = _CONTROL_ACTIONS.get(action)
    if method is None:
        raise OikodomeError(
            0, f"Recovery action {action!r} is not available; inspect the saved job again"
        )
    return getattr(session, method)(request_id, expected_revision=expected_revision)


def link_cloud_job(context_id, request_id, expected_revision, job_id):
    """Link one listed cloud job to an unconfirmed request; never submits."""
    _check_context(context_id)
    return ensure_job_session().link_unconfirmed(
        request_id, expected_revision=expected_revision, remote_job_id=job_id
    )


def cloud_lookup(request_id):
    """(saved revision, candidate dicts) from the last cloud lookup for this request.

    A finished listing is drained here, on the main thread, and its candidates
    stored; an unfinished one still reports no candidates. Returns (None, ())
    with no lookup for the request, and drops a lookup whose listing failed or
    whose session retired, so finding again starts clean.
    """
    lookup = state.cloud_lookups.get(request_id)
    if lookup is None:
        return None, ()
    if lookup["task"] is not None:
        session = state.job_session
        if session is None or not session.active:
            del state.cloud_lookups[request_id]
            return None, ()
        try:
            completions = session.drain(task=lookup["task"])
        except Exception:
            del state.cloud_lookups[request_id]
            return None, ()
        if not completions:
            return lookup["revision"], ()
        lookup["task"] = None
        try:
            result = session.deliver(completions[0], lambda value, *_: value)
            lookup["candidates"] = tuple(asdict(candidate) for candidate in result.candidates)
        except Exception:
            del state.cloud_lookups[request_id]
            return None, ()
    return lookup["revision"], lookup["candidates"]


# Recovery controls the Jobs panel and operators need, as module attributes.
RECOVERY_INTERFACE = (
    "cancel_prepared_job",
    "control_model_job",
    "link_cloud_job",
    "cloud_lookup",
    "local_job_recovery",
    "blockout_recovery",
)
# Runtime state the recovery controls read.
RECOVERY_STATE_FIELDS = ("job_session", "job_context_id", "cloud_lookups")


def check_recovery_interface():
    """Names of required recovery exports and state fields that are missing.

    The Jobs panel exposes recovery controls, so a missing export must fail
    at startup instead of raising AttributeError during an interrupted job.
    """
    missing = [name for name in RECOVERY_INTERFACE if not callable(globals().get(name))]
    missing += [name for name in RECOVERY_STATE_FIELDS if not hasattr(state, name)]
    return tuple(missing)


def ensure_prompt_jobs():
    session = ensure_job_session()
    if state.prompt_jobs is None:
        from .prompt_jobs import PromptJobs

        state.prompt_jobs = PromptJobs(session, state.job_store, online=provider_online)
    return state.prompt_jobs


def ensure_blockout_jobs():
    session = ensure_job_session()
    if state.blockout_jobs is None:
        from .blockout_jobs import BlockoutJobs

        state.blockout_jobs = BlockoutJobs(session, state.job_store, online=provider_online)
    return state.blockout_jobs


def ensure_image_jobs():
    session = ensure_job_session()
    if state.image_jobs is None:
        from .image_jobs import ImageJobs

        state.image_jobs = ImageJobs(session, state.job_store, online=online)
    return state.image_jobs


def ensure_mcp_jobs():
    session = ensure_job_session()
    if state.mcp_jobs is None:
        from .mcp_jobs import McpJobs

        state.mcp_jobs = McpJobs(session, state.job_store, online=provider_online)
    return state.mcp_jobs


def blockout_recovery(context_id):
    jobs = ensure_blockout_jobs()
    if context_id != state.job_context_id:
        raise OikodomeError(0, "The saved-plan context changed; inspect saved jobs again")
    return jobs.recovery


def show_job_views(records):
    """Merge display rows stably; the prototype limit never evicts scoped jobs."""
    records = tuple(records)
    order = list(dict.fromkeys(row.local_id for row in state.jobs_view))
    existing = set(order)
    added = list(dict.fromkeys(row.local_id for row in records if row.local_id not in existing))
    rows = {}
    for row in (*state.jobs_view, *records):
        previous = rows.get(row.local_id)
        if previous is None or row.meta.get("shared_job") or not previous.meta.get("shared_job"):
            rows[row.local_id] = row
    visible = []
    prototype_count = 0
    for identifier in (*reversed(added), *order):
        row = rows[identifier]
        if not row.meta.get("shared_job"):
            prototype_count += 1
            if prototype_count > 50:
                continue
        visible.append(row)
    state.jobs_view[:] = visible


def request_local_connection_check():
    """Probe the endpoint on a worker thread; the result lands in state.

    The models list is a picker, never a gate (M1 spike): a configured
    model missing from the list is reported as guidance, not failure.
    """
    import dataclasses

    config = local_config()
    if state.local_check_status == "pending":
        return
    state.local_check_status = "pending"
    state.local_check_label = "Checking the endpoint..."
    probe = LLMClient(dataclasses.replace(config, timeout=10.0))

    def work():
        try:
            models = probe.models()
        except Exception as error:
            if not isinstance(error, LLMError):
                log.exception("Local connection check failed unexpectedly")
            state.local_check_status = "error"
            state.local_check_label = f"Could not reach {config.base_url}: {error}"
            return
        finally:
            probe.close()
        shown = ", ".join(models[:5]) + (", ..." if len(models) > 5 else "")
        label = f"Connected to {config.base_url}. Models it offers: {shown}"
        if config.model not in models:
            label += (
                f". Your configured model ({config.model}) is not in that list; "
                "pick one it offers, or keep yours if the server accepts it by name"
            )
        state.local_check_status = "ok"
        state.local_check_label = label

    threading.Thread(target=work, name="oikodome-local-check", daemon=True).start()


def sync_catalog_context():
    """Retire the session and store when the endpoint selection changes."""
    if not on_main_thread():
        raise RuntimeError("Catalog context must be refreshed on Blender's main thread")
    if state.job_session is not None and not state.job_session.active:
        state.retire_jobs()
    current_selection = selection_id()
    if state.selection_id is None:
        state.selection_id = current_selection
    elif current_selection != state.selection_id:
        state.retire_jobs()
        state.job_store = None
        state.local_check_label = ""
        state.local_check_status = ""
        state.selection_id = current_selection


def enum_items(key):
    return state.enum_cache.get(key) or [("NONE", "Loading...", "Model list not loaded yet")]


def set_enum_items(key, items):
    state.enum_cache[key] = [tuple(item) for item in items] or [("NONE", "None available", "")]


MESSAGE_TTL = 8.0  # seconds a status line stays on screen; older ones read as if they were current


def set_message(text):
    import time

    state.last_message = text
    state.message_at = time.monotonic()


def message_visible(ttl=MESSAGE_TTL):
    """The last status line while it is fresh, else an empty string."""
    import time

    at = getattr(state, "message_at", 0.0)
    if not state.last_message or not at or time.monotonic() - at > ttl:
        return ""
    return state.last_message


def previews():
    import bpy.utils.previews

    if state.previews is None:
        state.previews = bpy.utils.previews.new()
    return state.previews


def shutdown():
    if state.manager:
        state.manager.shutdown()
    if state.mcp is not None:
        state.mcp.stop()
    if state.previews is not None:
        import bpy.utils.previews

        bpy.utils.previews.remove(state.previews)
    state.reset()
