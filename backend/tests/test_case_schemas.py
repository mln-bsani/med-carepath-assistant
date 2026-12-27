"""Unit tests for backend/app/cases/schemas.py (standard library unittest).

Run from the backend/ directory:
    python3 -m unittest tests.test_case_schemas -v
"""

import unittest
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from app.cases.schemas import (
    QUESTION_MAX_LENGTH,
    SCHEMA_VERSION,
    CaseCreateRequest,
    CaseLanguage,
    CaseRecord,
    CaseResponse,
    ConsentRecord,
    EscalationTrigger,
    RetentionMetadata,
)
from app.cases.status import CaseStatus

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
CASE_ID = "a" * 32
OWNER_UID = "test-owner-uid-123"
QUESTION = "I have a question about preparing for a blood test."


def valid_create(**overrides):
    data = {
        "question": QUESTION,
        "language": "en",
        "trigger": "user_requested",
        "consent": True,
        "consent_version": "mcpa-consent-v1",
    }
    data.update(overrides)
    return data


def valid_record(**overrides):
    data = {
        "case_id": CASE_ID,
        "owner_uid": OWNER_UID,
        "status": CaseStatus.SUBMITTED,
        "emergency_flag": False,
        "language": CaseLanguage.ENGLISH,
        "trigger": EscalationTrigger.USER_REQUESTED,
        "question_text": QUESTION,
        "consent": {"given": True, "version": "draft-v0", "recorded_at": T0},
        "created_at": T0,
        "updated_at": T0,
    }
    data.update(overrides)
    return CaseRecord(**data)


class CaseCreateRequestTests(unittest.TestCase):
    def test_valid_request(self):
        req = CaseCreateRequest(**valid_create())
        self.assertEqual(req.question, QUESTION)
        self.assertIs(req.language, CaseLanguage.ENGLISH)
        self.assertIs(req.trigger, EscalationTrigger.USER_REQUESTED)
        self.assertIs(req.consent, True)

    def test_all_languages_and_triggers_accepted(self):
        for lang in ("en", "ha"):
            for trig in ("emergency_detected", "needs_human", "user_requested"):
                with self.subTest(language=lang, trigger=trig):
                    req = CaseCreateRequest(**valid_create(language=lang, trigger=trig))
                    self.assertEqual(req.language.value, lang)
                    self.assertEqual(req.trigger.value, trig)

    def test_question_whitespace_is_stripped(self):
        req = CaseCreateRequest(**valid_create(question="  hello  \n"))
        self.assertEqual(req.question, "hello")

    def test_missing_required_fields_rejected(self):
        for field in ("question", "language", "trigger", "consent", "consent_version"):
            with self.subTest(missing=field):
                data = valid_create()
                del data[field]
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**data)

    def test_server_managed_and_identity_fields_rejected(self):
        extras = {
            "owner_uid": "x",
            "case_id": CASE_ID,
            "status": "submitted",
            "emergency_flag": True,
            "created_at": T0.isoformat(),
            "updated_at": T0.isoformat(),
            "name": "A Person",
            "phone": "0000",
            "address": "somewhere",
            "email": "a@b.c",
        }
        for key, value in extras.items():
            with self.subTest(extra=key):
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**valid_create(**{key: value}))

    def test_consent_must_be_exactly_true(self):
        for bad in (False, "true", "yes", 1, 0, None):
            with self.subTest(consent=repr(bad)):
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**valid_create(consent=bad))

    def test_question_must_be_non_blank_string(self):
        for bad in ("", "   ", "\n\t", None, 123, ["x"]):
            with self.subTest(question=repr(bad)):
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**valid_create(question=bad))

    def test_question_limit_constant_is_500(self):
        self.assertEqual(QUESTION_MAX_LENGTH, 500)

    def test_500_character_question_is_accepted(self):
        req = CaseCreateRequest(**valid_create(question="x" * 500))
        self.assertEqual(len(req.question), 500)

    def test_501_character_question_is_rejected(self):
        with self.assertRaises(ValidationError):
            CaseCreateRequest(**valid_create(question="x" * 501))

    def test_question_limit_applies_after_whitespace_stripping(self):
        padded = "  " + "x" * 500 + "  "
        req = CaseCreateRequest(**valid_create(question=padded))
        self.assertEqual(len(req.question), 500)

    def test_invalid_language_and_trigger_rejected(self):
        for bad in ("fr", "EN", "", "english", None, 1):
            with self.subTest(language=repr(bad)):
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**valid_create(language=bad))
        for bad in ("urgent", "NEEDS_HUMAN", "", None, 1):
            with self.subTest(trigger=repr(bad)):
                with self.assertRaises(ValidationError):
                    CaseCreateRequest(**valid_create(trigger=bad))

    def test_validation_error_does_not_echo_question_text(self):
        secret = "SECRET-HEALTH-TEXT"
        with self.assertRaises(ValidationError) as ctx:
            CaseCreateRequest(
                **valid_create(question=secret + "x" * QUESTION_MAX_LENGTH)
            )
        self.assertNotIn(secret, str(ctx.exception))

    def test_request_is_immutable(self):
        req = CaseCreateRequest(**valid_create())
        with self.assertRaises(ValidationError):
            req.question = "changed"


class ConsentRecordTests(unittest.TestCase):
    def test_valid(self):
        c = ConsentRecord(given=True, version="draft-v0", recorded_at=T0)
        self.assertIs(c.given, True)

    def test_consent_false_rejected(self):
        with self.assertRaises(ValidationError):
            ConsentRecord(given=False, version="draft-v0", recorded_at=T0)

    def test_bad_version_rejected(self):
        for bad in ("", None, 1, "v" * 65):
            with self.subTest(version=repr(bad)):
                with self.assertRaises(ValidationError):
                    ConsentRecord(given=True, version=bad, recorded_at=T0)

    def test_naive_datetime_rejected(self):
        with self.assertRaises(ValidationError):
            ConsentRecord(given=True, version="v", recorded_at=datetime(2026, 1, 1))


class RetentionMetadataTests(unittest.TestCase):
    def test_default_means_no_approved_policy(self):
        r = RetentionMetadata()
        self.assertIs(r.policy_approved, False)
        self.assertIsNone(r.policy_version)
        self.assertIsNone(r.expires_at)

    def test_expiry_without_approved_policy_rejected(self):
        with self.assertRaises(ValidationError):
            RetentionMetadata(expires_at=T1)
        with self.assertRaises(ValidationError):
            RetentionMetadata(policy_approved=False, policy_version="p1", expires_at=T1)

    def test_approved_policy_requires_version(self):
        with self.assertRaises(ValidationError):
            RetentionMetadata(policy_approved=True)

    def test_approved_policy_with_expiry_accepted(self):
        r = RetentionMetadata(policy_approved=True, policy_version="p1", expires_at=T1)
        self.assertEqual(r.expires_at, T1)

    def test_naive_expiry_rejected(self):
        with self.assertRaises(ValidationError):
            RetentionMetadata(
                policy_approved=True, policy_version="p1", expires_at=datetime(2027, 1, 1)
            )


class CaseRecordTests(unittest.TestCase):
    def test_valid_record_defaults(self):
        rec = valid_record()
        self.assertIs(rec.status, CaseStatus.SUBMITTED)
        self.assertEqual(rec.schema_version, SCHEMA_VERSION)
        self.assertIs(rec.retention.policy_approved, False)
        self.assertIsNone(rec.retention.expires_at)

    def test_status_string_is_coerced_and_invalid_rejected(self):
        self.assertIs(valid_record(status="under_review").status, CaseStatus.UNDER_REVIEW)
        for bad in ("reopened", "SUBMITTED", "", None, 1):
            with self.subTest(status=repr(bad)):
                with self.assertRaises(ValidationError):
                    valid_record(status=bad)

    def test_missing_required_fields_rejected(self):
        required = (
            "case_id", "owner_uid", "status", "emergency_flag", "language",
            "trigger", "question_text", "consent", "created_at", "updated_at",
        )
        base = dict(
            case_id=CASE_ID, owner_uid=OWNER_UID, status="submitted",
            emergency_flag=False, language="en", trigger="needs_human",
            question_text=QUESTION,
            consent={"given": True, "version": "v", "recorded_at": T0},
            created_at=T0, updated_at=T0,
        )
        for field in required:
            with self.subTest(missing=field):
                data = dict(base)
                del data[field]
                with self.assertRaises(ValidationError):
                    CaseRecord(**data)

    def test_extra_fields_rejected(self):
        for key in ("name", "phone", "address", "email", "ip_address"):
            with self.subTest(extra=key):
                with self.assertRaises(ValidationError):
                    valid_record(**{key: "x"})

    def test_record_question_text_limit_is_500(self):
        self.assertEqual(len(valid_record(question_text="x" * 500).question_text), 500)
        with self.assertRaises(ValidationError):
            valid_record(question_text="x" * 501)

    def test_bad_case_id_rejected(self):
        for bad in ("", "short", "a/b" + "c" * 30, "a" * 65, "has space" + "a" * 20, None):
            with self.subTest(case_id=repr(bad)):
                with self.assertRaises(ValidationError):
                    valid_record(case_id=bad)

    def test_bad_owner_uid_rejected(self):
        for bad in ("", "u" * 129, None, 5):
            with self.subTest(owner_uid=repr(bad)):
                with self.assertRaises(ValidationError):
                    valid_record(owner_uid=bad)

    def test_naive_datetimes_rejected(self):
        naive = datetime(2026, 1, 1, 12, 0)
        with self.assertRaises(ValidationError):
            valid_record(created_at=naive)
        with self.assertRaises(ValidationError):
            valid_record(updated_at=naive)

    def test_updated_before_created_rejected(self):
        with self.assertRaises(ValidationError):
            valid_record(created_at=T1, updated_at=T0)

    def test_datetimes_normalised_to_utc(self):
        plus_one = timezone(timedelta(hours=1))
        local = datetime(2026, 1, 1, 13, 0, tzinfo=plus_one)  # == 12:00 UTC
        rec = valid_record(created_at=local, updated_at=local)
        self.assertEqual(rec.created_at.utcoffset(), timedelta(0))
        self.assertEqual(rec.created_at, T0)

    def test_valid_positive_integer_schema_versions_accepted(self):
        for good in (1, 2, 10, 999):
            with self.subTest(schema_version=good):
                self.assertEqual(valid_record(schema_version=good).schema_version, good)

    def test_boolean_schema_version_rejected(self):
        for bad in (True, False):
            with self.subTest(schema_version=bad):
                with self.assertRaises(ValidationError):
                    valid_record(schema_version=bad)

    def test_non_positive_or_non_integer_schema_version_rejected(self):
        for bad in (0, -1, "1", 1.0, 1.5, None):
            with self.subTest(schema_version=repr(bad)):
                with self.assertRaises(ValidationError):
                    valid_record(schema_version=bad)

    def test_record_is_immutable(self):
        rec = valid_record()
        with self.assertRaises(ValidationError):
            rec.status = CaseStatus.CLOSED

    def test_no_unnecessary_identifier_fields_exist(self):
        banned = {"name", "full_name", "phone", "email", "address", "ip", "location"}
        for model in (CaseCreateRequest, CaseRecord, CaseResponse):
            with self.subTest(model=model.__name__):
                self.assertFalse(banned & set(model.model_fields))


class CaseResponseTests(unittest.TestCase):
    EXPECTED_FIELDS = {
        "case_id", "status", "language", "trigger",
        "emergency_flag", "created_at", "updated_at",
    }

    def test_exposes_exactly_the_allow_listed_fields(self):
        resp = CaseResponse.from_record(valid_record())
        self.assertEqual(set(resp.model_dump()), self.EXPECTED_FIELDS)
        self.assertEqual(set(CaseResponse.model_fields), self.EXPECTED_FIELDS)

    def test_private_data_is_not_exposed(self):
        resp = CaseResponse.from_record(valid_record())
        dumped = resp.model_dump_json()
        for private_value in (OWNER_UID, QUESTION, "draft-v0"):
            with self.subTest(value=private_value):
                self.assertNotIn(private_value, dumped)
        for private_key in ("owner_uid", "question_text", "consent", "retention"):
            self.assertNotIn(private_key, resp.model_dump())

    def test_values_copied_correctly(self):
        rec = valid_record(
            status=CaseStatus.UNDER_REVIEW, emergency_flag=True,
            language=CaseLanguage.HAUSA, trigger=EscalationTrigger.EMERGENCY_DETECTED,
            created_at=T0, updated_at=T1,
        )
        resp = CaseResponse.from_record(rec)
        self.assertEqual(resp.case_id, CASE_ID)
        self.assertIs(resp.status, CaseStatus.UNDER_REVIEW)
        self.assertIs(resp.emergency_flag, True)
        self.assertIs(resp.language, CaseLanguage.HAUSA)
        self.assertIs(resp.trigger, EscalationTrigger.EMERGENCY_DETECTED)
        self.assertEqual(resp.updated_at, T1)

    def test_json_dump_uses_plain_strings(self):
        data = CaseResponse.from_record(valid_record()).model_dump(mode="json")
        self.assertEqual(data["status"], "submitted")
        self.assertEqual(data["language"], "en")
        self.assertEqual(data["trigger"], "user_requested")

    def test_extra_fields_rejected_on_direct_construction(self):
        data = CaseResponse.from_record(valid_record()).model_dump()
        data["owner_uid"] = OWNER_UID
        with self.assertRaises(ValidationError):
            CaseResponse(**data)


if __name__ == "__main__":
    unittest.main()
