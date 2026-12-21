"""Pure case-status model for M-CPA Phase 3A (Human Escalation foundation).

This module only defines the allowed case statuses and which status
transitions are permitted. It has no I/O: no Firestore, no Firebase Auth,
no HTTP, no logging.

IMPORTANT: Defining these statuses does NOT mean any case management,
human review, or notification workflow exists. The statuses
"under_review", "awaiting_patient_info" and "referral_provided" describe
future human-review states. Do not present them to patients as real
events until a verified, tested workflow exists.
"""

from __future__ import annotations

from enum import Enum
from types import MappingProxyType
from typing import FrozenSet, Mapping, Union


class CaseStatus(str, Enum):
    """Controlled set of case statuses (exact string values are stored data)."""

    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    AWAITING_PATIENT_INFO = "awaiting_patient_info"
    REFERRAL_PROVIDED = "referral_provided"
    CLOSED = "closed"
    CLOSED_NO_REVIEW = "closed_no_review"


# A status may be given as a CaseStatus member or as its exact string value.
StatusInput = Union[CaseStatus, str]

# Read-only transition table: current status -> statuses it may move to.
# A status that is absent from a target set is NOT allowed. Staying in the
# same status is not a transition and is not allowed either.
ALLOWED_TRANSITIONS: Mapping[CaseStatus, FrozenSet[CaseStatus]] = MappingProxyType(
    {
        CaseStatus.SUBMITTED: frozenset(
            {CaseStatus.UNDER_REVIEW, CaseStatus.CLOSED_NO_REVIEW}
        ),
        CaseStatus.UNDER_REVIEW: frozenset(
            {
                CaseStatus.AWAITING_PATIENT_INFO,
                CaseStatus.REFERRAL_PROVIDED,
                CaseStatus.CLOSED,
            }
        ),
        CaseStatus.AWAITING_PATIENT_INFO: frozenset(
            {CaseStatus.UNDER_REVIEW, CaseStatus.CLOSED}
        ),
        CaseStatus.REFERRAL_PROVIDED: frozenset({CaseStatus.CLOSED}),
        CaseStatus.CLOSED: frozenset(),
        CaseStatus.CLOSED_NO_REVIEW: frozenset(),
    }
)


def parse_status(value: object) -> CaseStatus:
    """Convert a CaseStatus or exact status string into a CaseStatus.

    Matching is strict: no case folding and no whitespace trimming.

    Raises:
        TypeError: if value is neither a CaseStatus nor a str.
        ValueError: if value is a str that is not a known status.
    The offending value is deliberately not echoed in the error message.
    """
    if isinstance(value, CaseStatus):
        return value
    if not isinstance(value, str):
        raise TypeError(
            f"Case status must be a CaseStatus or str, got {type(value).__name__}."
        )
    try:
        return CaseStatus(value)
    except ValueError:
        raise ValueError("Unknown case status.") from None


def allowed_next_statuses(current: StatusInput) -> FrozenSet[CaseStatus]:
    """Return the statuses that a case in `current` may move to."""
    return ALLOWED_TRANSITIONS[parse_status(current)]


def is_terminal_status(status: StatusInput) -> bool:
    """Return True if no further transition is possible from `status`."""
    return len(allowed_next_statuses(status)) == 0


def is_transition_allowed(current: StatusInput, target: StatusInput) -> bool:
    """Return True only if moving from `current` to `target` is permitted.

    Raises TypeError or ValueError (see parse_status) if either argument is
    not a valid status. Invalid input is never silently treated as allowed.
    """
    return parse_status(target) in allowed_next_statuses(current)
