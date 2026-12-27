"""Reviewer assignment, decisions, consent withdrawal and audit (Phase 3B).

Related records live in separate collections because CaseRecord forbids
unknown fields. Every state change and its audit event commit together.
No notification or referral is ever sent by this module.
"""

import logging
import re
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.cases.repository import AUDIT_COLLECTION_NAME, COLLECTION_NAME, CaseRecordInvalidError, document_to_record
from app.cases.retention import _is_aware, is_expired
from app.cases.schemas import CASE_ID_PATTERN, CaseRecord
from app.cases.status import CaseStatus, is_terminal_status, is_transition_allowed

logger = logging.getLogger(__name__)

# Proposed collection names.
ASSIGNMENTS = "case_reviewer_assignments"
DECISIONS = "case_reviewer_decisions"
AUDIT = AUDIT_COLLECTION_NAME
WITHDRAWALS = "case_consent_withdrawals"
FOLLOWUPS = "case_patient_followups"
RELATED_COLLECTIONS = (ASSIGNMENTS, DECISIONS, AUDIT, WITHDRAWALS, FOLLOWUPS)

QUEUE_LIMIT = 100
RESPONSE_MAX_LENGTH = 4000
OPEN_STATUSES = (
    CaseStatus.SUBMITTED,
    CaseStatus.UNDER_REVIEW,
    CaseStatus.AWAITING_PATIENT_INFO,
    CaseStatus.REFERRAL_PROVIDED,
)


class ReviewAction(str, Enum):
    REQUEST_INFORMATION = "request_information"
    PROVIDE_REFERRAL_GUIDANCE = "provide_referral_guidance"
    RESPOND_AND_CLOSE = "respond_and_close"
    RESUME_REVIEW = "resume_review"
    CLOSE = "close"


ACTION_TARGETS = {
    ReviewAction.REQUEST_INFORMATION: CaseStatus.AWAITING_PATIENT_INFO,
    ReviewAction.PROVIDE_REFERRAL_GUIDANCE: CaseStatus.REFERRAL_PROVIDED,
    ReviewAction.RESPOND_AND_CLOSE: CaseStatus.CLOSED,
    ReviewAction.RESUME_REVIEW: CaseStatus.UNDER_REVIEW,
    ReviewAction.CLOSE: CaseStatus.CLOSED,
}
TEXT_REQUIRED = {
    ReviewAction.REQUEST_INFORMATION,
    ReviewAction.PROVIDE_REFERRAL_GUIDANCE,
    ReviewAction.RESPOND_AND_CLOSE,
}


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)

    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    action: ReviewAction
    expected_status: CaseStatus
    response_text: Optional[str] = Field(default=None, max_length=RESPONSE_MAX_LENGTH)
    safety_attested: StrictBool = False

    @model_validator(mode="after")
    def _text_rules(self) -> "DecisionRequest":
        if self.action in TEXT_REQUIRED:
            if not self.response_text:
                raise ValueError("A response is required for this action.")
            if self.safety_attested is not True:
                raise ValueError("The reviewer must attest to the response safety rules.")
        if self.action is ReviewAction.RESUME_REVIEW and (self.response_text or self.safety_attested):
            raise ValueError("Resume takes no response or safety attestation.")
        if self.action is ReviewAction.CLOSE and (self.response_text or self.safety_attested):
            raise ValueError("Close takes no response or safety attestation.")
        return self


class PatientFollowupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True)

    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    response_text: str = Field(min_length=1, max_length=RESPONSE_MAX_LENGTH)


class ReviewError(Exception):
    message = "Case service is unavailable."

    def __init__(self, message: Optional[str] = None) -> None:
        super().__init__(message or self.message)


class ReviewNotFound(ReviewError):
    message = "Case not found."


class ReviewConflict(ReviewError):
    message = "The case changed or this action is not allowed. Reload the case."


class ReviewUnavailable(ReviewError):
    pass


def firestore_transaction(client: Any, work: Callable[[Any], Any]) -> Any:
    from google.cloud import firestore

    @firestore.transactional
    def run(transaction: Any) -> Any:
        return work(transaction)

    return run(client.transaction())


def _live(record: CaseRecord, now: datetime) -> bool:
    """Same fail-closed rule as owner reads: no valid approved expiry, not visible."""
    retention = record.retention
    if (
        retention.policy_approved is not True
        or not retention.policy_version
        or not _is_aware(retention.expires_at)
    ):
        return False
    return not is_expired(retention.expires_at, now)


class ReviewStore:
    def __init__(
        self,
        client_factory: Callable[[], Any],
        project_guard: Callable[[Any], None],
        transaction_runner: Callable[..., Any] = firestore_transaction,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._client_factory = client_factory
        self._guard = project_guard
        self._transaction = transaction_runner
        self._clock = clock

    # -- internals ---------------------------------------------------------

    def _safe(self, operation: str, work: Callable[[Any], Any]) -> Any:
        try:
            client = self._client_factory()
            self._guard(client)
            return work(client)
        except ReviewError:
            raise
        except Exception as exc:  # noqa: BLE001 - class name only
            logger.warning("Review %s failed (%s).", operation, type(exc).__name__)
            raise ReviewUnavailable() from None

    def _atomic(self, operation: str, work: Callable[[Any, Any], Any]) -> Any:
        return self._safe(
            operation, lambda client: self._transaction(client, lambda t: work(client, t))
        )

    @staticmethod
    def _read(client: Any, collection: str, doc_id: str, t: Any = None) -> Optional[dict]:
        snapshot = client.collection(collection).document(doc_id).get(transaction=t)
        return snapshot.to_dict() if snapshot.exists else None

    def _load(self, client: Any, case_id: str, t: Any = None, owner: Optional[str] = None) -> CaseRecord:
        if not isinstance(case_id, str) or not re.fullmatch(CASE_ID_PATTERN, case_id):
            raise ReviewNotFound()
        data = self._read(client, COLLECTION_NAME, case_id, t)
        if data is None or (owner is not None and data.get("owner_uid") != owner):
            raise ReviewNotFound()
        try:
            record = document_to_record(case_id, data)
        except CaseRecordInvalidError:
            raise ReviewUnavailable() from None
        if not _live(record, self._clock()):
            raise ReviewNotFound()
        return record

    def _require_consent(self, client: Any, case_id: str, t: Any = None) -> None:
        if self._read(client, WITHDRAWALS, case_id, t) is not None:
            raise ReviewConflict("Consent was withdrawn for this case.")

    @staticmethod
    def _rows(client: Any, collection: str, case_id: str) -> list:
        query = client.collection(collection).where("case_id", "==", case_id)
        return sorted((s.to_dict() for s in query.stream()), key=lambda r: r["created_at"])

    def _audit_data(
        self, record: CaseRecord, actor: str, role: str, action: str,
        from_status: CaseStatus, to_status: CaseStatus, decision_id: Optional[str] = None,
        safety_attested: bool = False,
    ) -> dict:
        return {
            "case_id": record.case_id,
            "actor_uid": actor,
            "actor_role": role,
            "action": action,
            "consent_version": record.consent.version,
            "retention_policy_version": record.retention.policy_version,
            "from_status": from_status.value,
            "to_status": to_status.value,
            "decision_id": decision_id,
            "safety_attested": safety_attested,
            "created_at": self._clock(),
            "expires_at": record.retention.expires_at,
        }

    def _write_audit(self, client: Any, t: Any, data: dict) -> None:
        t.create(client.collection(AUDIT).document(uuid.uuid4().hex), data)

    def _set_status(self, client: Any, t: Any, record: CaseRecord, target: CaseStatus) -> None:
        t.update(
            client.collection(COLLECTION_NAME).document(record.case_id),
            {"status": target.value, "updated_at": max(self._clock(), record.updated_at)},
        )

    # -- reviewer ----------------------------------------------------------

    def queue(self) -> dict:
        def work(client: Any) -> dict:
            items, truncated = [], False
            # Filter emergency flags in Python to avoid a composite Firestore index.
            for state in OPEN_STATUSES:
                query = (
                    client.collection(COLLECTION_NAME)
                    .where("status", "==", state.value)
                    .limit(QUEUE_LIMIT)
                )
                snapshots = list(query.stream())
                truncated = truncated or len(snapshots) == QUEUE_LIMIT
                for snap in snapshots:
                    try:
                        record = document_to_record(snap.id, snap.to_dict())
                    except CaseRecordInvalidError:
                        logger.warning("Review queue skipped an invalid record.")
                        continue
                    if not _live(record, self._clock()):
                        continue
                    if self._read(client, WITHDRAWALS, record.case_id) is not None:
                        continue
                    items.append({
                        "case_id": record.case_id,
                        "status": record.status.value,
                        "language": record.language.value,
                        "emergency_flag": record.emergency_flag,
                        "created_at": record.created_at,
                        "assigned": self._read(client, ASSIGNMENTS, record.case_id) is not None,
                    })
            items.sort(key=lambda i: (not i["emergency_flag"], i["created_at"]))
            return {"cases": items, "truncated": truncated}

        return self._safe("queue", work)

    def view(self, case_id: str, reviewer: str) -> dict:
        def read(client: Any, t: Any) -> tuple:
            record = self._load(client, case_id, t)
            self._require_consent(client, case_id, t)
            assignment = self._read(client, ASSIGNMENTS, case_id, t)
            self._write_audit(client, t, self._audit_data(
                record, reviewer, "reviewer", "case_viewed", record.status, record.status))
            return record, assignment

        record, assignment = self._atomic("view", read)
        decisions = self._safe("view", lambda c: self._rows(c, DECISIONS, case_id))
        patient_followups = self._safe("view", lambda c: self._rows(c, FOLLOWUPS, case_id))
        responses = [_public_response(d, "human_reviewer") for d in decisions]
        responses.extend(_public_response(d, "patient") for d in patient_followups)
        responses.sort(key=lambda item: item["created_at"])
        mine = bool(assignment) and assignment.get("reviewer_uid") == reviewer
        return {
            "case_id": record.case_id,
            "status": record.status.value,
            "language": record.language.value,
            "trigger": record.trigger.value,
            "emergency_flag": record.emergency_flag,
            "question_text": record.question_text,
            "created_at": record.created_at,
            "consent_version": record.consent.version,
            "consent_recorded_at": record.consent.recorded_at,
            "assigned_to_me": mine,
            "assigned_at": assignment.get("assigned_at") if assignment else None,
            "allowed_actions": [
                a.value for a, target in ACTION_TARGETS.items()
                if mine and is_transition_allowed(record.status, target) and not (record.status == CaseStatus.AWAITING_PATIENT_INFO and a == ReviewAction.RESPOND_AND_CLOSE)
            ],
            "responses": responses,
        }

    def assign(self, case_id: str, reviewer: str) -> dict:
        def work(client: Any, t: Any) -> dict:
            record = self._load(client, case_id, t)
            self._require_consent(client, case_id, t)
            existing = self._read(client, ASSIGNMENTS, case_id, t)
            if existing is not None:
                if existing.get("reviewer_uid") != reviewer:
                    raise ReviewConflict("Case is assigned to someone else.")
                return {"case_id": case_id, "status": record.status.value}
            if is_terminal_status(record.status):
                raise ReviewConflict("Case is closed.")
            target = record.status
            if record.status is CaseStatus.SUBMITTED:
                target = CaseStatus.UNDER_REVIEW
            t.create(client.collection(ASSIGNMENTS).document(case_id), {
                "case_id": case_id,
                "reviewer_uid": reviewer,
                "assigned_at": self._clock(),
                "expires_at": record.retention.expires_at,
            })
            if target is not record.status:
                self._set_status(client, t, record, target)
            self._write_audit(client, t, self._audit_data(
                record, reviewer, "reviewer", "case_assigned", record.status, target))
            return {"case_id": case_id, "status": target.value}

        return self._atomic("assign", work)

    def decide(self, case_id: str, reviewer: str, request: DecisionRequest) -> dict:
        decision_id = f"{case_id}_{request.request_id}"

        def work(client: Any, t: Any) -> dict:
            record = self._load(client, case_id, t)
            self._require_consent(client, case_id, t)
            assignment = self._read(client, ASSIGNMENTS, case_id, t)
            previous = self._read(client, DECISIONS, decision_id, t)
            if not assignment or assignment.get("reviewer_uid") != reviewer:
                raise ReviewConflict("Assign the case to yourself first.")
            if previous is not None:  # safe retry of the same submission
                if (
                    previous["action"],
                    previous["response_text"],
                    previous.get("safety_attested", False),
                ) != (
                    request.action.value,
                    request.response_text or None,
                    request.safety_attested,
                ):
                    raise ReviewConflict()
                return {"case_id": case_id, "status": previous["to_status"]}
            target = ACTION_TARGETS[request.action]
            if record.status is not request.expected_status or not is_transition_allowed(
                record.status, target
            ):
                raise ReviewConflict()
            t.create(client.collection(DECISIONS).document(decision_id), {
                "decision_id": decision_id,
                "case_id": case_id,
                "reviewer_uid": reviewer,
                "action": request.action.value,
                "response_text": request.response_text or None,
                "safety_attested": request.safety_attested,
                "source": "human_reviewer",
                "from_status": record.status.value,
                "to_status": target.value,
                "created_at": self._clock(),
                "expires_at": record.retention.expires_at,
            })
            self._set_status(client, t, record, target)
            self._write_audit(client, t, self._audit_data(
                record, reviewer, "reviewer", request.action.value,
                record.status, target, decision_id, request.safety_attested))
            return {"case_id": case_id, "status": target.value}

        return self._atomic("decide", work)

    def audit_history(self, case_id: str) -> list:
        def work(client: Any) -> list:
            self._load(client, case_id)
            self._require_consent(client, case_id)
            keys = ("actor_role", "action", "consent_version", "retention_policy_version", "from_status", "to_status", "safety_attested", "created_at")
            return [{k: row.get(k) for k in keys} for row in self._rows(client, AUDIT, case_id)]

        return self._safe("audit", work)

    # -- owner -------------------------------------------------------------

    def followup(self, case_id: str, owner: str) -> dict:
        def work(client: Any) -> dict:
            record = self._load(client, case_id, owner=owner)
            withdrawal = self._read(client, WITHDRAWALS, case_id)
            responses = (
                [_public_response(d, "human_reviewer") for d in self._rows(client, DECISIONS, case_id)]
                + [_public_response(d, "patient") for d in self._rows(client, FOLLOWUPS, case_id)]
            )
            responses.sort(key=lambda item: item["created_at"])
            return {
                "case_id": case_id,
                "status": record.status.value,
                "emergency_flag": record.emergency_flag,
                "consent_version": record.consent.version,
                "consent_recorded_at": record.consent.recorded_at,
                "consent_withdrawn_at": withdrawal.get("withdrawn_at") if withdrawal else None,
                "responses": responses,
            }

        return self._safe("followup", work)

    def submit_patient_followup(
        self, case_id: str, owner: str, request: PatientFollowupRequest
    ) -> dict:
        followup_id = f"{case_id}_{request.request_id}"

        def work(client: Any, t: Any) -> dict:
            record = self._load(client, case_id, t, owner=owner)
            self._require_consent(client, case_id, t)
            previous = self._read(client, FOLLOWUPS, followup_id, t)
            if previous is not None:
                if previous.get("response_text") != request.response_text:
                    raise ReviewConflict()
                return {"case_id": case_id, "status": previous["to_status"]}
            assignment = self._read(client, ASSIGNMENTS, case_id, t)
            if not assignment:
                raise ReviewConflict("The case has no active reviewer assignment.")
            if record.status is not CaseStatus.AWAITING_PATIENT_INFO:
                raise ReviewConflict("The case is not awaiting patient information.")
            target = CaseStatus.UNDER_REVIEW
            if not is_transition_allowed(record.status, target):
                raise ReviewConflict()
            now = self._clock()
            t.create(client.collection(FOLLOWUPS).document(followup_id), {
                "followup_id": followup_id,
                "case_id": case_id,
                "response_text": request.response_text,
                "source": "patient",
                "from_status": record.status.value,
                "to_status": target.value,
                "created_at": now,
                "expires_at": record.retention.expires_at,
            })
            self._set_status(client, t, record, target)
            self._write_audit(client, t, self._audit_data(
                record, owner, "owner", "patient_followup_submitted",
                record.status, target))
            return {"case_id": case_id, "status": target.value}

        return self._atomic("patient_followup", work)

    def withdraw(self, case_id: str, owner: str) -> dict:
        def work(client: Any, t: Any) -> dict:
            record = self._load(client, case_id, t, owner=owner)
            if self._read(client, WITHDRAWALS, case_id, t) is not None:
                return {"case_id": case_id, "status": record.status.value, "consent_withdrawn": True}
            target = record.status
            for candidate in (CaseStatus.CLOSED_NO_REVIEW, CaseStatus.CLOSED):
                if is_transition_allowed(record.status, candidate):
                    target = candidate
                    break
            t.create(client.collection(WITHDRAWALS).document(case_id), {
                "case_id": case_id,
                "consent_version": record.consent.version,
                "withdrawn_at": self._clock(),
                "created_at": self._clock(),
                "expires_at": record.retention.expires_at,
            })
            if target is not record.status:
                self._set_status(client, t, record, target)
            self._write_audit(client, t, self._audit_data(
                record, owner, "owner", "consent_withdrawn", record.status, target))
            return {"case_id": case_id, "status": target.value, "consent_withdrawn": True}

        return self._atomic("withdraw", work)


def _public_response(record: dict, source: str) -> dict:
    """Allow-listed response; never includes reviewer UID or private metadata."""
    return {
        "id": record.get("decision_id") or record.get("followup_id"),
        "source": source,
        "action": record.get("action", "patient_followup"),
        "response_text": record.get("response_text"),
        "created_at": record["created_at"],
    }
