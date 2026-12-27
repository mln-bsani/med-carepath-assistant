"""Case data models for M-CPA Phase 3A (Pydantic v2).

Pure data definitions only: no Firestore, no Firebase Auth, no API routes,
no I/O. Review and notification workflows are implemented separately;
these schemas do not trigger them.

Layers:
  CaseCreateRequest - the ONLY thing a client may send when creating a case.
  CaseRecord        - the full server-side record (includes owner_uid).
  CaseResponse      - the allow-listed view safe to return to the case owner.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Optional

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from app.cases.status import CaseStatus

SCHEMA_VERSION = 1

# Consistent with the existing M-CPA question limit.
QUESTION_MAX_LENGTH = 500
OWNER_UID_MAX_LENGTH = 128  # Firebase UIDs are at most 128 characters.
VERSION_LABEL_MAX_LENGTH = 64
# Safe as a Firestore document ID (no "/"); fits uuid4().hex (32 chars).
CASE_ID_PATTERN = r"^[A-Za-z0-9_-]{16,64}$"


class CaseLanguage(str, Enum):
    ENGLISH = "en"
    HAUSA = "ha"


class EscalationTrigger(str, Enum):
    EMERGENCY_DETECTED = "emergency_detected"
    NEEDS_HUMAN = "needs_human"
    USER_REQUESTED = "user_requested"


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


# Timezone-aware only (naive datetimes are rejected), normalised to UTC.
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
CaseId = Annotated[StrictStr, Field(pattern=CASE_ID_PATTERN)]
OwnerUid = Annotated[
    StrictStr, Field(min_length=1, max_length=OWNER_UID_MAX_LENGTH)
]
VersionLabel = Annotated[
    StrictStr, Field(min_length=1, max_length=VERSION_LABEL_MAX_LENGTH)
]


class _CaseModel(BaseModel):
    """Shared config: unknown fields forbidden, immutable, inputs not echoed."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
    )


class ConsentRecord(_CaseModel):
    """Consent metadata. The version is chosen by the server, not the client."""

    given: StrictBool
    version: VersionLabel
    recorded_at: UtcDatetime

    @field_validator("given")
    @classmethod
    def _consent_must_be_given(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Consent must be given to store a case.")
        return value


class RetentionMetadata(_CaseModel):
    """Retention metadata WITHOUT assuming any policy has been approved.

    Defaults mean "no approved retention policy yet". An expiry date is only
    valid when an approved policy version is recorded alongside it.
    """

    policy_approved: StrictBool = False
    policy_version: Optional[VersionLabel] = None
    expires_at: Optional[UtcDatetime] = None

    @model_validator(mode="after")
    def _check_consistency(self) -> "RetentionMetadata":
        if self.policy_approved and self.policy_version is None:
            raise ValueError("An approved policy needs a policy_version.")
        if self.expires_at is not None and not self.policy_approved:
            raise ValueError("expires_at requires an approved policy.")
        return self


class CaseCreateRequest(_CaseModel):
    """Everything a client may send when creating a case.

    Case ID, owner UID, status, emergency flag and timestamps are
    server-managed and are rejected here as unknown fields. The client must
    echo the exact consent-copy version returned by the server. trigger is
    a client hint only; the server must re-check emergencies itself.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    question: StrictStr = Field(min_length=1, max_length=QUESTION_MAX_LENGTH)
    language: CaseLanguage
    trigger: EscalationTrigger
    consent: StrictBool
    consent_version: VersionLabel

    @field_validator("consent")
    @classmethod
    def _consent_must_be_true(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Explicit consent is required.")
        return value


class CaseRecord(_CaseModel):
    """Full server-side case record. Never return this directly to a client."""

    case_id: CaseId
    owner_uid: OwnerUid
    status: CaseStatus
    emergency_flag: StrictBool
    language: CaseLanguage
    trigger: EscalationTrigger
    question_text: StrictStr = Field(min_length=1, max_length=QUESTION_MAX_LENGTH)
    consent: ConsentRecord
    retention: RetentionMetadata = Field(default_factory=RetentionMetadata)
    created_at: UtcDatetime
    updated_at: UtcDatetime
    schema_version: StrictInt = Field(default=SCHEMA_VERSION, ge=1)

    @model_validator(mode="after")
    def _updated_not_before_created(self) -> "CaseRecord":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot be earlier than created_at.")
        return self


class CaseResponse(_CaseModel):
    """Fields safe to show the case owner.

    Deliberately excludes owner_uid, question_text, consent and retention.
    Built field by field so new CaseRecord fields are never exposed by accident.
    """

    case_id: CaseId
    status: CaseStatus
    language: CaseLanguage
    trigger: EscalationTrigger
    emergency_flag: StrictBool
    created_at: UtcDatetime
    updated_at: UtcDatetime

    @classmethod
    def from_record(cls, record: CaseRecord) -> "CaseResponse":
        return cls(
            case_id=record.case_id,
            status=record.status,
            language=record.language,
            trigger=record.trigger,
            emergency_flag=record.emergency_flag,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )
