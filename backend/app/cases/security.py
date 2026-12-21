"""Case access-control rules for M-CPA Phase 3A.

Pure logic only: no Firestore, no Firebase Auth, no API routes, no I/O.

This module assumes a LATER layer has already verified the caller's identity
and extracted a trusted UID. It does not authenticate anyone.

Rules:
  * Only the case owner (exact owner_uid match) may access a case.
  * A missing case, another user's case and an invalid requester UID are all
    reported identically (CaseNotFoundError), so case IDs cannot be probed.
  * Owner-facing output is limited to an explicit allow-list of fields.
  * Reviewer access is NOT implemented here. A reviewer UID is simply a
    non-owner and is denied. Reviewer workflows are Phase 3B.

Nothing here implies that any human review or notification exists.
"""

import hmac
from typing import Any

from app.cases.schemas import OWNER_UID_MAX_LENGTH, CaseRecord, CaseResponse

# Fields an owner may see. Written out separately from CaseResponse on
# purpose: if CaseResponse ever gains a field, owner_view fails loudly
# instead of silently exposing it.
OWNER_VISIBLE_FIELDS = frozenset(
    {
        "case_id",
        "status",
        "language",
        "trigger",
        "emergency_flag",
        "created_at",
        "updated_at",
    }
)


class CaseNotFoundError(Exception):
    """Case missing OR not accessible. Deliberately indistinguishable.

    The message is fixed and never includes a UID or case ID.
    """

    def __init__(self) -> None:
        super().__init__("Case not found.")


def _is_valid_uid(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= OWNER_UID_MAX_LENGTH


def is_owner(record: Any, requester_uid: Any) -> bool:
    """Return True only if requester_uid exactly matches the record's owner.

    Fails closed: any unexpected input returns False and never raises.
    """
    if not isinstance(record, CaseRecord):
        return False
    if not _is_valid_uid(requester_uid):
        return False
    try:
        return hmac.compare_digest(
            record.owner_uid.encode("utf-8"),
            requester_uid.encode("utf-8"),
        )
    except UnicodeEncodeError:
        return False


def authorize_owner_access(record: Any, requester_uid: Any) -> CaseRecord:
    """Return the record if the requester owns it, else raise CaseNotFoundError."""
    if not is_owner(record, requester_uid):
        raise CaseNotFoundError()
    return record


def owner_view(record: Any, requester_uid: Any) -> dict[str, Any]:
    """Return the allow-listed, JSON-safe view of a case for its owner.

    Raises:
        CaseNotFoundError: the requester is not the owner (or case is missing).
        RuntimeError: the response fields no longer match OWNER_VISIBLE_FIELDS.
    """
    owned = authorize_owner_access(record, requester_uid)
    data = CaseResponse.from_record(owned).model_dump(mode="json")
    if frozenset(data) != OWNER_VISIBLE_FIELDS:
        raise RuntimeError("Owner response fields do not match the allow-list.")
    return data
