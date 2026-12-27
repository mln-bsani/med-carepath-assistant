"""Internal helper used by cleanup_cli so one operator command covers all case data.

Each related record carries the approved case expiry at the top level, so it
can be purged even if the parent case has already been removed. Do not invoke
this module as a separate operational command.
"""

from datetime import datetime
from typing import Any

from app.cases.cleanup import MAX_BATCH_LIMIT, _eligible as _case_retention_eligible
from app.cases.repository import COLLECTION_NAME
from app.cases.review import RELATED_COLLECTIONS
from app.cases.retention import _is_aware, is_expired

BATCH = 200


def purge_expired(
    client: Any,
    now: datetime,
    apply: bool = False,
    max_batches: int = 1,
    batch_limit: int = BATCH,
) -> dict:
    """Return per-collection counts. A dry run counts at most one batch."""
    if not _is_aware(now):
        raise ValueError("now must be timezone-aware.")
    if not isinstance(apply, bool):
        raise ValueError("apply must be a bool.")
    if type(max_batches) is not int or not 1 <= max_batches <= 20:
        raise ValueError("max_batches must be an integer from 1 to 20.")
    if type(batch_limit) is not int or not 1 <= batch_limit <= MAX_BATCH_LIMIT:
        raise ValueError("batch_limit must be an integer from 1 to 500.")
    counts = {}
    more_may_remain = False
    parent_cache = {}
    for name in RELATED_COLLECTIONS:
        total = 0
        batches = 0
        while batches < max_batches:
            query = client.collection(name).where("expires_at", "<=", now).limit(batch_limit)
            snapshots = list(query.stream())
            batches += 1
            eligible = []
            for snapshot in snapshots:
                data = snapshot.to_dict()
                expires_at = data.get("expires_at") if isinstance(data, dict) else None
                case_id = data.get("case_id") if isinstance(data, dict) else None
                if not isinstance(case_id, str) or not _is_aware(expires_at) or not is_expired(expires_at, now):
                    more_may_remain = True
                    continue
                if case_id not in parent_cache:
                    parent = client.collection(COLLECTION_NAME).document(case_id).get()
                    if parent.exists:
                        parent_cache[case_id] = (True, _case_retention_eligible(parent.to_dict(), now))
                    else:
                        parent_cache[case_id] = (False, True)
                parent_exists, parent_eligible = parent_cache[case_id]
                if parent_exists and not parent_eligible:
                    more_may_remain = True
                    continue
                if parent_exists and apply:
                    # Never delete review/audit records while the parent case remains.
                    more_may_remain = True
                    continue
                eligible.append(snapshot)
            total += len(eligible)
            if not apply:
                more_may_remain = more_may_remain or len(snapshots) == batch_limit or len(eligible) < len(snapshots)
                break
            if not snapshots:
                break
            # Malformed rows can block the query; stop rather than loop forever.
            if len(eligible) < len(snapshots):
                more_may_remain = True
                break
            for snapshot in eligible:
                snapshot.reference.delete()
            if len(snapshots) < batch_limit:
                break
            if batches == max_batches:
                more_may_remain = True
        counts[name] = total
    counts["more_may_remain"] = more_may_remain
    return counts
