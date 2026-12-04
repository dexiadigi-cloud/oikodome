# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Main-thread pump: keeps the MCP server and the jobs view current from a timer."""

import logging

import bpy

from . import runtime

log = logging.getLogger("oikodome.pump")
ACTIVE_INTERVAL = 0.25
IDLE_INTERVAL = 0.6
_running = False
_job_rows = None  # what job views last drew; compared each tick, never persisted


def start():
    global _running
    if bpy.app.background or _running:
        return
    bpy.app.timers.register(_tick, first_interval=0.5, persistent=True)
    _running = True


def stop():
    global _running
    if _running:
        try:
            bpy.app.timers.unregister(_tick)
        except ValueError:
            pass
    _running = False


def _tick():
    try:
        _process()
    except Exception:  # an exception here would silently kill the timer
        log.exception("pump tick failed")
    manager = runtime.state.manager
    return ACTIVE_INTERVAL if manager is not None and manager.has_active() else IDLE_INTERVAL


def _process():
    from . import file_state, mcp_service

    runtime.sync_catalog_context()
    changed = mcp_service.follow_online_access()
    mcp_service.process_pending()
    # A change delivered during a sculpt or paint stroke is marked once it ends.
    file_state.flush()
    if _jobs_changed():
        changed = True
    if changed:
        redraw()


def _job_row(row):
    return (
        row.local_id,
        row.status,
        row.error,
        row.progress,
        len(row.files),
        row.meta.get("saved_revision"),
        tuple(row.meta.get("status_notes", ())),
    )


def _jobs_changed():
    """Report whether drawn job rows changed since the last tick."""
    global _job_rows
    rows = (
        runtime.state.job_context_id,
        runtime.online(),
        tuple(_job_row(row) for row in runtime.state.jobs_view),
    )
    if rows == _job_rows:
        return False
    _job_rows = rows
    return True


def redraw():
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type in ("VIEW_3D", "PREFERENCES"):
                for region in area.regions:
                    if region.type in ("UI", "HEADER", "WINDOW"):
                        region.tag_redraw()
