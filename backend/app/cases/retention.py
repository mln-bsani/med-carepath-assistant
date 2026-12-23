"""Retention date logic for M-CPA cases. Pure functions, no I/O.

No retention period is chosen here. The caller supplies retention_days.
The 1..3650 bound only rejects nonsense input; it is not a policy.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

MIN_RETENTION_DAYS = 1
MAX_RETENTION_DAYS = 3650


def _is_aware(value: Any) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() is not None
    )


def compute_expiry(created_at: datetime, retention_days: int) -> datetime:
    """Return created_at + retention_days, in UTC."""
    if not _is_aware(created_at):
        raise ValueError("created_at must be timezone-aware.")
    if (
        isinstance(retention_days, bool)
        or not isinstance(retention_days, int)
        or not MIN_RETENTION_DAYS <= retention_days <= MAX_RETENTION_DAYS
    ):
        raise ValueError("retention_days is out of range.")
    return created_at.astimezone(timezone.utc) + timedelta(days=retention_days)


def is_expired(expires_at: Any, now: datetime) -> bool:
    """True only if expires_at is a valid aware datetime at or before now.

    A missing or invalid expiry is NOT expired, so such records are never
    hidden or deleted by mistake. `now` must be timezone-aware.
    """
    if not _is_aware(now):
        raise ValueError("now must be timezone-aware.")
    if not _is_aware(expires_at):
        return False
    return expires_at <= now
