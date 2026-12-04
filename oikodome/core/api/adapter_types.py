# SPDX-FileCopyrightText: 2026 Scenario Inc.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared job-adapter vocabulary: errors and the Estimate type. No bpy.

These types are the contract between the job coordinator and any
adapter. They began life inside the hosted SDK adapter; the local
provider is now the only adapter, so the vocabulary lives here on
its own. Messages are endpoint-neutral.
"""

import json
import threading
from dataclasses import dataclass, field
from decimal import Decimal


class AdapterError(RuntimeError):
    """Safe text for UI/worker boundaries; never include response bodies or URLs."""


class AdapterStatusError(AdapterError):
    """The endpoint replied with a non-success HTTP status; the text stays sanitized.

    The status separates a service reply from a lost response. Callers decide
    which statuses are definitive refusals; a 5xx can follow an applied change.
    """

    def __init__(self, status_code, message, retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        # Seconds the reply's Retry-After asked for, or None; never shown to the user.
        self.retry_after = retry_after

    def __reduce__(self):
        # args holds only the message, so copy and pickle must pass the status too.
        return type(self), (self.status_code, str(self), self.retry_after)


class AdapterUnreachable(AdapterError):
    """No HTTP reply arrived: a timeout, a refused or a dropped connection.

    For a write the request may still have been applied.
    """

    def __init__(self):
        super().__init__("Could not reach the endpoint")

    def __reduce__(self):
        return type(self), ()


class EstimateStartedJob(AdapterError):
    """A dry-run response carried a job, so the service may have started real work.

    No Estimate is issued and nothing is sent again. `job_id` is the job's
    identifier when it is readable, otherwise None.
    """

    def __init__(self, job_id=None):
        named = f"job {job_id}" if job_id else "an unreadable job"
        super().__init__(f"The endpoint returned {named} for a price check; nothing was sent again")
        self.job_id = job_id

    def __reduce__(self):
        return type(self), (self.job_id,)


# Set once any dry run in this process returns a job.
ESTIMATE_STARTED_JOB = threading.Event()


def _reject_constant(value):
    raise ValueError(f"Invalid JSON constant {value}")


def _json(raw, *, exact=False):
    try:
        result = json.loads(
            raw, parse_float=Decimal if exact else float, parse_constant=_reject_constant
        )
    except (ValueError, UnicodeError, RecursionError):
        # Deeply nested arrays or objects exceed the decoder's recursion limit.
        raise AdapterError("The endpoint returned invalid JSON") from None
    if not isinstance(result, dict):
        raise AdapterError("The endpoint returned an unexpected response")
    return result


@dataclass(frozen=True)
class Estimate:
    """Immutable payload/response bytes; dict access returns a fresh copy."""

    operation: str
    target_id: str
    project_id: str | None
    cost: Decimal
    payload_json: bytes = field(repr=False)
    response_json: bytes = field(repr=False)
    scope: object = field(repr=False)
    issued_at: float = field(repr=False)
    # Loop nodes in a quoted workflow definition; None when coverage is unknown.
    loop_steps: int | None = 0

    @property
    def payload(self):
        return json.loads(self.payload_json)

    @property
    def details(self):
        return _json(self.response_json, exact=True)
