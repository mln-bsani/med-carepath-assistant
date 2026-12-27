"""Operator command for expired-case cleanup. Prints counts only.

Safe dry run (default, deletes nothing), from backend/:
    python3 -m app.cases.cleanup_cli

A dry run previews ONLY the first batch. Nothing changes, so repeating it
shows the same batch.

Explicit deletion (only when the owner has intentionally approved it):
    MCPA_CLEANUP_DELETE_CONFIRM=delete-expired-cases python3 -m app.cases.cleanup_cli --delete

Continuing when more than one batch exists:
    Each run is bounded (--batch-limit, default 200, max 500). If the output
    says more_may_remain=yes, run the same command again, or raise
    --max-batches (1 to 20, delete mode only) to process several batches in
    one run. Re-running is safe: deleted records are gone and nothing
    unexpired or ineligible is ever touched.

The same command also previews/deletes expired reviewer assignments, decisions,
audit events, consent withdrawals and patient follow-up records. These related
records use the case expiry and share the same dry-run/confirmation/batch limits.

Stop reasons:
    complete              the last batch was not full; nothing more to do
    batch_cap             --max-batches reached; run again to continue
    dry_run_preview_only  dry run shows the first batch only
    no_progress           a full batch deleted nothing: expired records that are
                          not eligible (unapproved or malformed retention) are
                          blocking it. This tool never deletes them.
    failures              one or more deletes failed; check and re-run

Both modes run the project guard first on every batch
(MCPA_CASE_ENVIRONMENT must be "development" and the client's project must
equal MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID). The existing
get_firestore_client() is reused; no Firebase app is created here.
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional, Sequence

from app.cases.review_retention import purge_expired
from app.cases.cleanup import (
    DEFAULT_BATCH_LIMIT,
    CleanupError,
    cleanup_expired_cases,
)
from app.core.project_guard import ProjectIsolationError, verify_development_project

CONFIRM_ENV = "MCPA_CLEANUP_DELETE_CONFIRM"
CONFIRM_VALUE = "delete-expired-cases"
MAX_BATCHES_LIMIT = 20


def _default_factory() -> Any:
    from app.core.firebase import get_firestore_client

    return get_firestore_client()


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    client_factory: Optional[Callable[[], Any]] = None,
    now: Optional[datetime] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> int:
    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description="Expired-case cleanup (dry-run by default).")
    parser.add_argument("--delete", action="store_true", help="really delete (needs confirmation variable)")
    parser.add_argument("--batch-limit", type=int, default=DEFAULT_BATCH_LIMIT)
    parser.add_argument("--max-batches", type=int, default=1)
    args = parser.parse_args(argv)

    if args.delete and env.get(CONFIRM_ENV) != CONFIRM_VALUE:
        print("Refused: deletion needs explicit owner confirmation. Nothing was changed.")
        return 2
    if not 1 <= args.max_batches <= MAX_BATCHES_LIMIT:
        print("Invalid --max-batches. Nothing was changed.")
        return 1

    factory = client_factory or _default_factory
    run_now = now or datetime.now(timezone.utc)
    cap = args.max_batches if args.delete else 1
    totals = {"scanned": 0, "deleted": 0, "would_delete": 0, "skipped": 0, "failed": 0}
    batches = 0
    more = False
    stop = "complete"

    try:
        while True:
            result = cleanup_expired_cases(
                factory,
                run_now,
                environ=env,
                dry_run=not args.delete,
                batch_limit=args.batch_limit,
            )
            batches += 1
            for key in totals:
                totals[key] += getattr(result, key)
            more = result.batch_full
            if not result.batch_full:
                stop = "complete"
                break
            if result.failed:
                stop = "failures"
                break
            if not args.delete:
                stop = "dry_run_preview_only"
                break
            if result.deleted == 0:
                stop = "no_progress"
                break
            if batches >= cap:
                stop = "batch_cap"
                break
    except (CleanupError, ProjectIsolationError, ValueError):
        print(
            f"Cleanup could not run. batches_completed={batches} "
            f"deleted_so_far={totals['deleted']}"
        )
        return 1

    # One guarded operator command covers cases and every Phase 3B related collection.
    try:
        related_client = factory()
        verify_development_project(related_client, env)
        related_counts = purge_expired(
            related_client, run_now, apply=args.delete,
            max_batches=args.max_batches if args.delete else 1,
            batch_limit=args.batch_limit,
        )
        related_more = related_counts.pop("more_may_remain", False)
        more = more or related_more
        if related_more and stop == "complete":
            stop = "batch_cap" if args.delete else "dry_run_preview_only"
    except Exception as exc:  # noqa: BLE001 - never print project or document details
        print(f"Related-record cleanup could not run ({type(exc).__name__}).")
        return 1

    print(
        f"mode={'DELETE' if args.delete else 'DRY-RUN'} batches={batches} "
        f"scanned={totals['scanned']} deleted={totals['deleted']} "
        f"would_delete={totals['would_delete']} skipped={totals['skipped']} "
        f"failed={totals['failed']} more_may_remain={'yes' if more else 'no'} stop={stop}"
        f" related_records={related_counts}"
    )
    if more and stop in ("batch_cap", "dry_run_preview_only"):
        print("More records may remain. Run the same command again to continue.")
    if stop == "no_progress":
        print("Records blocking this batch are not eligible for deletion "
              "(unapproved or malformed retention) and are never deleted by this tool.")
    return 1 if totals["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
