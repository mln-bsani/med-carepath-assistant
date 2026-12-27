"""Expired-case cleanup (backstop for Firestore TTL) for M-CPA.

Operator-run only; this module has no HTTP surface.

Safety:
  * Dry-run by default. Nothing is deleted unless dry_run=False.
  * The same project guard used by the repository runs first, on every
    call; on failure no collection is touched.
  * A document is deleted only if retention.policy_approved is True AND
    retention.policy_version is a non-blank string AND
    retention.expires_at is a valid timestamp at or before `now`. This is
    re-checked locally, whatever the query returned. Unapproved or
    malformed retention records are never deleted.
  * Bounded batches. Idempotent: a re-run finds nothing left to delete.
  * batch_full is True when the batch hit its limit, meaning more
    records MAY remain; run again to continue.
  * Logs contain counts and exception class names only.

Known limit: expired records that are not eligible (unapproved or
malformed) can fill the front of a batch and stall progress. They are never
deleted by this tool; investigate them in the Firebase console.

The query uses the positional where(field, op, value) form. Newer
google-cloud-firestore releases may warn about it; it still works.

Related Phase 3B top-level collections are handled by the unified operator
CLI after eligible parent cases are deleted. Nested subcollections remain
outside this cleanup workflow and require a separate retention policy.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping, Optional

from app.cases.retention import _is_aware, is_expired
from app.core.project_guard import verify_development_project

logger = logging.getLogger(__name__)

COLLECTION = "cases"
EXPIRY_FIELD = "retention.expires_at"
DEFAULT_BATCH_LIMIT = 200
MAX_BATCH_LIMIT = 500


class CleanupError(Exception):
    def __init__(self) -> None:
        super().__init__("Cleanup could not run.")


@dataclass(frozen=True)
class CleanupResult:
    scanned: int
    deleted: int
    would_delete: int
    skipped: int
    failed: int
    dry_run: bool
    batch_full: bool


def _retention_of(data: Any) -> Mapping[str, Any]:
    retention = data.get("retention") if isinstance(data, dict) else None
    return retention if isinstance(retention, dict) else {}


def _eligible(data: Any, now: datetime) -> bool:
    retention = _retention_of(data)
    version = retention.get("policy_version")
    return (
        retention.get("policy_approved") is True
        and isinstance(version, str)
        and version.strip() != ""
        and is_expired(retention.get("expires_at"), now)
    )


def cleanup_expired_cases(
    client_factory: Callable[[], Any],
    now: datetime,
    *,
    environ: Optional[Mapping[str, str]] = None,
    dry_run: bool = True,
    batch_limit: int = DEFAULT_BATCH_LIMIT,
) -> CleanupResult:
    if not _is_aware(now):
        raise ValueError("now must be timezone-aware.")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a bool.")
    if (
        isinstance(batch_limit, bool)
        or not isinstance(batch_limit, int)
        or not 1 <= batch_limit <= MAX_BATCH_LIMIT
    ):
        raise ValueError("batch_limit is out of range.")

    client = None
    failed = False
    try:
        client = client_factory()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cleanup client failed (%s).", type(exc).__name__)
        failed = True
    if failed:
        raise CleanupError()

    verify_development_project(client, environ)  # raises ProjectIsolationError

    rows = None
    try:
        query = (
            client.collection(COLLECTION)
            .where(EXPIRY_FIELD, "<=", now)
            .limit(batch_limit)
        )
        rows = list(query.stream())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cleanup query failed (%s).", type(exc).__name__)
        failed = True
    if failed:
        raise CleanupError()

    scanned = deleted = would_delete = skipped = failures = 0
    for snap in rows:
        scanned += 1
        if not _eligible(snap.to_dict(), now):
            skipped += 1
            continue
        if dry_run:
            would_delete += 1
            continue
        try:
            snap.reference.delete()
            deleted += 1
        except Exception as exc:  # noqa: BLE001
            failures += 1
            logger.warning("Cleanup delete failed (%s).", type(exc).__name__)

    batch_full = scanned >= batch_limit
    logger.info(
        "Cleanup finished: scanned=%d deleted=%d would_delete=%d skipped=%d "
        "failed=%d dry_run=%s batch_full=%s",
        scanned, deleted, would_delete, skipped, failures, dry_run, batch_full,
    )
    return CleanupResult(
        scanned, deleted, would_delete, skipped, failures, dry_run, batch_full
    )
