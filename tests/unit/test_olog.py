# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Oikodome log: local, rotating, never holding secrets.

The log exists because Blender's Info Log shows only short
reports and the system console is not actionable on macOS, so
a failed job's real cause would otherwise have nowhere to go.
"""

from oikodome.core.jobs import olog


def test_log_event_writes_lane_stage_request_and_error(tmp_path):
    olog.log_event(tmp_path, "blockout READING request=r1 error=ValueError('x')")

    text = (tmp_path / "oikodome.log").read_text()
    assert "blockout READING request=r1" in text
    assert "ValueError" in text


def test_log_job_failure_appends_and_keeps_an_excerpt(tmp_path):
    olog.log_job_failure(
        tmp_path,
        lane="blockout",
        stage="READING",
        request_id="r2",
        error=ValueError("not a plan"),
        excerpt='[{"name": "Tree"',
    )
    olog.log_job_failure(
        tmp_path, lane="blockout", stage="POLLING", request_id="r2", error="stopped"
    )

    text = (tmp_path / "oikodome.log").read_text()
    assert "request=r2" in text
    assert "Tree" in text
    assert "POLLING" in text


def test_log_event_never_raises_on_an_unwritable_directory(tmp_path):
    missing = tmp_path / "no-such-dir"

    olog.log_event(missing, "blockout POLLING request=r3 error=boom")

    assert not (missing / "oikodome.log").exists()
