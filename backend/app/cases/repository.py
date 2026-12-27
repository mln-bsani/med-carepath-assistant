"""Firestore case repository adapter for M-CPA Phase 3A.

Reuses the project's existing Firestore client via
app.core.firebase.get_firestore_client(). It never sets up Firebase itself,
and that import happens lazily so importing this module has no side effects.

Rules enforced here:
  * The caller passes an authenticated UID verified by a LATER layer. A UID
    supplied by an untrusted client must never be passed in.
  * Only the owner can create, read or list their cases (security.py rules).
  * Public methods return ONLY the allow-listed owner view, never the
    full CaseRecord.
  * Missing, foreign and malformed-ID cases are indistinguishable
    (CaseNotFoundError).
  * Storage failures surface as fixed-message errors. Logs contain only the
    operation name and exception class, never UIDs, case text or Firestore
    messages.
  * Reviewer authorization is implemented in separate Phase 3B services; this repository remains owner-scoped.

Nothing here implies that any human review, referral or notification exists.
"""

import hmac
import logging
from datetime import datetime, timezone
import re
from enum import Enum
from typing import Any, Callable, Optional

from pydantic import ValidationError

from app.cases.schemas import CASE_ID_PATTERN, CaseRecord
from app.cases.security import (
    CaseNotFoundError,
    _is_valid_uid,  # reused so UID rules are defined in exactly one place
    is_owner,
    owner_view,
)
from app.cases.status import CaseStatus
from app.cases.retention import _is_aware, is_expired
from app.core.project_guard import verify_development_project

logger = logging.getLogger(__name__)

COLLECTION_NAME = "cases"
AUDIT_COLLECTION_NAME = "case_audit_events"
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 50

_CASE_ID_RE = re.compile(CASE_ID_PATTERN)


class CaseRepositoryError(Exception):
    """Storage failure. The message is fixed and never contains private data."""

    default_message = "Case storage is unavailable."

    def __init__(self) -> None:
        super().__init__(self.default_message)


class CaseRecordInvalidError(CaseRepositoryError):
    default_message = "Stored case record is invalid."


class CaseAlreadyExistsError(CaseRepositoryError):
    default_message = "Case already exists."


class OwnerMismatchError(CaseRepositoryError):
    default_message = "Case owner does not match the authenticated user."


def _plain(value: Any) -> Any:
    """Convert enums to plain values so Firestore stores simple types."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def record_to_document(record: CaseRecord) -> dict[str, Any]:
    """Serialise a record for Firestore. Datetimes stay timezone-aware."""
    return _plain(record.model_dump(mode="python"))


def document_to_record(doc_id: str, data: Any) -> CaseRecord:
    """Validate stored data as a CaseRecord, or raise CaseRecordInvalidError."""
    if not isinstance(data, dict):
        raise CaseRecordInvalidError()
    try:
        record = CaseRecord.model_validate(data)
    except ValidationError:
        raise CaseRecordInvalidError() from None
    if record.case_id != doc_id:
        raise CaseRecordInvalidError()
    return record


def _raw_owner_matches(data: Any, uid: str) -> bool:
    """Owner check on raw (possibly corrupt) data, used only to decide whether
    a corrupt document may be reported as invalid or must look 'not found'."""
    raw = data.get("owner_uid") if isinstance(data, dict) else None
    if not _is_valid_uid(raw):
        return False
    try:
        return hmac.compare_digest(raw.encode("utf-8"), uid.encode("utf-8"))
    except UnicodeEncodeError:
        return False


class FirestoreCaseRepository:
    """Owner-scoped case storage on top of the existing Firestore client."""

    def __init__(
        self,
        client_factory: Optional[Callable[[], Any]] = None,
        project_guard: Optional[Callable[[Any], None]] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._client_factory = client_factory
        # EVERY construction path is project-guarded. project_guard=None means
        # "use the real guard", never "no guard". The only way to skip the
        # guard is the explicit, test-only for_tests() constructor below.
        self._project_guard = (
            project_guard if project_guard is not None else verify_development_project
        )
        self._clock = clock if clock is not None else (lambda: datetime.now(timezone.utc))

    @classmethod
    def for_tests(
        cls,
        client_factory: Callable[[], Any],
        clock: Optional[Callable[[], datetime]] = None,
    ) -> "FirestoreCaseRepository":
        """TEST-ONLY. Builds a repository with NO project guard.

        Production code must never call this. A test scans the production
        sources and fails if it does.
        """

        def no_project_guard(_client: Any) -> None:
            return None

        return cls(client_factory=client_factory, project_guard=no_project_guard, clock=clock)

    # -- internals ---------------------------------------------------------

    def _client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        # Lazy import: reuse the existing integration, never create a second one.
        from app.core.firebase import get_firestore_client

        return get_firestore_client()

    def _collection(self) -> Any:
        client = self._client()
        self._project_guard(client)  # checked on EVERY operation, never cached
        return client.collection(COLLECTION_NAME)

    def _is_expired(self, record: CaseRecord) -> bool:
        retention = record.retention
        expires_at = retention.expires_at
        policy_version = retention.policy_version
        # Missing, unapproved or malformed retention must never make a case
        # live forever. Hide it from owner reads; cleanup still will not
        # delete it unless an approved, valid expiry is explicitly present.
        if (retention.policy_approved is not True
                or not isinstance(policy_version, str)
                or not policy_version.strip()
                or not _is_aware(expires_at)):
            return True
        try:
            now = self._clock()
            if not _is_aware(now):
                return True
            return is_expired(expires_at, now)
        except Exception:  # noqa: BLE001 - a bad clock hides the case (fail closed)
            return True

    @staticmethod
    def _storage_error(operation: str, exc: Exception) -> CaseRepositoryError:
        # Class name only: Firestore messages can contain paths or data.
        logger.warning(
            "Case repository %s failed (%s).", operation, type(exc).__name__
        )
        return CaseRepositoryError()

    # -- public API --------------------------------------------------------

    def create_case(self, record: CaseRecord, authenticated_uid: str) -> dict[str, Any]:
        """Store a new case and return the owner's allow-listed view.

        `record` must be built by the server. Its owner_uid must equal the
        authenticated UID. Existing documents are never overwritten.
        """
        if not isinstance(record, CaseRecord):
            raise TypeError("record must be a CaseRecord.")
        if not is_owner(record, authenticated_uid):
            raise OwnerMismatchError()
        if record.status is not CaseStatus.SUBMITTED:
            raise ValueError("New cases must start as submitted.")

        document = record_to_document(record)
        try:
            client = self._client()
            self._project_guard(client)
            case_ref = client.collection(COLLECTION_NAME).document(record.case_id)
            audit_ref = client.collection(AUDIT_COLLECTION_NAME).document(
                f"{record.case_id}_submitted"
            )
            batch = client.batch()
            batch.create(case_ref, document)
            batch.create(audit_ref, {
                "case_id": record.case_id,
                "actor_uid": authenticated_uid,
                "actor_role": "owner",
                "action": "case_submitted",
                "from_status": None,
                "to_status": record.status.value,
                "consent_version": record.consent.version,
                "retention_policy_version": record.retention.policy_version,
                "created_at": record.created_at,
                "expires_at": record.retention.expires_at,
            })
            batch.commit()
        except Exception as exc:  # noqa: BLE001 - mapped to safe errors below
            # Matches google.api_core.exceptions.AlreadyExists by class name,
            # so this module needs no Google imports.
            if type(exc).__name__ == "AlreadyExists":
                logger.warning("Case repository create refused: already exists.")
                raise CaseAlreadyExistsError() from None
            raise self._storage_error("create", exc) from None
        return owner_view(record, authenticated_uid)

    def get_case_for_owner(self, case_id: str, authenticated_uid: str) -> dict[str, Any]:
        """Return the owner's allow-listed view of one case.

        Raises CaseNotFoundError for missing, foreign or malformed-ID cases.
        """
        if not isinstance(case_id, str) or _CASE_ID_RE.fullmatch(case_id) is None:
            raise CaseNotFoundError()
        if not _is_valid_uid(authenticated_uid):
            raise CaseNotFoundError()

        try:
            snapshot = self._collection().document(case_id).get()
            exists = bool(snapshot.exists)
            data = snapshot.to_dict() if exists else None
        except Exception as exc:  # noqa: BLE001
            raise self._storage_error("get", exc) from None

        if not exists:
            raise CaseNotFoundError()

        try:
            record = document_to_record(case_id, data)
        except CaseRecordInvalidError:
            if not _raw_owner_matches(data, authenticated_uid):
                raise CaseNotFoundError() from None
            raise
        if self._is_expired(record):
            raise CaseNotFoundError()
        return owner_view(record, authenticated_uid)

    def list_cases_for_owner(
        self, authenticated_uid: str, limit: int = DEFAULT_LIST_LIMIT
    ) -> list[dict[str, Any]]:
        """Return allow-listed views of the owner's cases, newest first.

        Unusable (corrupt or foreign) documents are skipped and counted in
        the log. Ordering is done in Python to avoid needing a Firestore index.
        """
        if not _is_valid_uid(authenticated_uid):
            raise CaseNotFoundError()
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_LIST_LIMIT
        ):
            raise ValueError(f"limit must be an integer from 1 to {MAX_LIST_LIMIT}.")

        try:
            query = (
                self._collection()
                .where("owner_uid", "==", authenticated_uid)
                .limit(limit)
            )
            rows = [(snap.id, snap.to_dict()) for snap in query.stream()]
        except Exception as exc:  # noqa: BLE001
            raise self._storage_error("list", exc) from None

        records: list[CaseRecord] = []
        skipped = 0
        for doc_id, data in rows:
            try:
                record = document_to_record(doc_id, data)
            except CaseRecordInvalidError:
                skipped += 1
                continue
            if not is_owner(record, authenticated_uid):
                skipped += 1
                continue
            if self._is_expired(record):
                continue
            records.append(record)
        if skipped:
            logger.warning(
                "Case repository list skipped %d unusable record(s).", skipped
            )

        records.sort(key=lambda r: (r.created_at, r.case_id), reverse=True)
        return [owner_view(r, authenticated_uid) for r in records]
