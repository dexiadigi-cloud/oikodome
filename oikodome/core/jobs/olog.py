# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Oikodome log: a rotating file beside the job store.

Blender's Info Log shows only short reports, and the system console is
not actionable on macOS, so job failures record their real cause here.
The file never leaves the machine. It never holds keys, prompts, or
account records: callers pass a stage, a request id, and error text
only, plus a short excerpt of a model reply when a plan fails to
parse. Logging never raises; a missing or unwritable directory just
means nothing is recorded.
"""

import logging
import pathlib
from logging.handlers import RotatingFileHandler

LOG_NAME = "oikodome.log"
MAX_BYTES = 1_000_000
BACKUP_COUNT = 3
LOGGER_NAME = "oikodome"

_handlers = {}


def log_path(state_dir):
    """The log file for an extension state directory."""
    return pathlib.Path(state_dir) / LOG_NAME


def _logger_for(state_dir):
    path = log_path(state_dir)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    if str(path) not in _handlers:
        handler = RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        _handlers[str(path)] = handler
    return logger


def log_event(state_dir, message, *, level=logging.ERROR):
    """Append one line to the log; silently skip when it cannot open."""
    try:
        _logger_for(state_dir).log(level, "%s", message)
        for handler in _handlers.values():
            handler.flush()
    except Exception:
        pass


def log_job_failure(state_dir, *, lane, stage, request_id, error, excerpt=""):
    """Record one failed job step with its cause, never with secrets."""
    detail = f"{lane} {stage} request={request_id} error={error!r}"
    if excerpt:
        detail += f" excerpt={excerpt!r}"
    log_event(state_dir, detail)
