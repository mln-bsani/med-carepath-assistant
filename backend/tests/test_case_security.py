"""Unit tests for backend/app/cases/security.py (standard library unittest).

Run from the backend/ directory:
    python3 -m unittest tests.test_case_security -v
"""

import ast
import inspect
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import app.cases.security as security
from app.cases.schemas import (
    CaseLanguage,
    CaseRecord,
    EscalationTrigger,
)
from app.cases.security import (
    OWNER_VISIBLE_FIELDS,
    CaseNotFoundError,
    authorize_owner_access,
    is_owner,
    owner_view,
)
from app.cases.status import CaseStatus

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
CASE_ID = "c" * 32
OWNER = "owner-uid-AAA"
OTHER = "other-uid-BBB"
QUESTION = "PRIVATE-QUESTION-TEXT about a blood test."
CONSENT_VERSION = "private-consent-v0"


def make_record(**overrides):
    data = {
        "case_id": CASE_ID,
        "owner_uid": OWNER,
        "status": CaseStatus.SUBMITTED,
        "emergency_flag": False,
        "language": CaseLanguage.ENGLISH,
        "trigger": EscalationTrigger.USER_REQUESTED,
        "question_text": QUESTION,
        "consent": {"given": True, "version": CONSENT_VERSION, "recorded_at": T0},
        "created_at": T0,
        "updated_at": T0,
    }
    data.update(overrides)
    return CaseRecord(**data)


class IsOwnerTests(unittest.TestCase):
    def test_owner_is_accepted(self):
        self.assertIs(is_owner(make_record(), OWNER), True)

    def test_other_user_is_rejected(self):
        self.assertIs(is_owner(make_record(), OTHER), False)

    def test_comparison_is_exact(self):
        record = make_record()
        lookalikes = [
            OWNER.lower(),
            OWNER.upper(),
            " " + OWNER,
            OWNER + " ",
            OWNER + "x",
            OWNER[:-1],
            OWNER + "\n",
        ]
        for bad in lookalikes:
            with self.subTest(uid=repr(bad)):
                self.assertIs(is_owner(record, bad), False)

    def test_invalid_requester_uid_fails_closed(self):
        record = make_record()
        bad_values = [
            None, "", 0, 5, 1.5, True, b"owner-uid-AAA", ["x"], object(),
            "u" * 129, "\ud800",  # over-length and lone surrogate
        ]
        for bad in bad_values:
            with self.subTest(uid=repr(bad)):
                self.assertIs(is_owner(record, bad), False)

    def test_non_record_input_fails_closed(self):
        for bad in (None, {}, {"owner_uid": OWNER}, "record", 5, object()):
            with self.subTest(record=repr(bad)):
                self.assertIs(is_owner(bad, OWNER), False)

    def test_owner_with_unusual_but_valid_uid(self):
        weird = "ünï-ùid_123:abc"
        self.assertIs(is_owner(make_record(owner_uid=weird), weird), True)
        self.assertIs(is_owner(make_record(owner_uid=weird), "uni-uid_123:abc"), False)

    def test_status_does_not_change_ownership(self):
        for status in CaseStatus:
            with self.subTest(status=status.value):
                record = make_record(status=status)
                self.assertIs(is_owner(record, OWNER), True)
                self.assertIs(is_owner(record, OTHER), False)

    def test_reviewer_like_uid_is_denied(self):
        # Reviewer access is not implemented in Phase 3A: a reviewer is a non-owner.
        for uid in ("reviewer", "admin", "reviewer-uid-1", "system"):
            with self.subTest(uid=uid):
                self.assertIs(is_owner(make_record(), uid), False)


class AuthorizeOwnerAccessTests(unittest.TestCase):
    def test_owner_gets_the_record_back(self):
        record = make_record()
        self.assertIs(authorize_owner_access(record, OWNER), record)

    def test_non_owner_is_denied(self):
        with self.assertRaises(CaseNotFoundError):
            authorize_owner_access(make_record(), OTHER)

    def test_missing_case_is_denied(self):
        with self.assertRaises(CaseNotFoundError):
            authorize_owner_access(None, OWNER)

    def test_invalid_uid_is_denied(self):
        for bad in (None, "", 5, "u" * 129):
            with self.subTest(uid=repr(bad)):
                with self.assertRaises(CaseNotFoundError):
                    authorize_owner_access(make_record(), bad)

    def _failure_signature(self, record, uid):
        try:
            authorize_owner_access(record, uid)
        except Exception as exc:  # noqa: BLE001 - signature comparison only
            return (type(exc), exc.args, str(exc))
        self.fail("Expected access to be denied.")

    def test_all_denial_reasons_look_identical(self):
        record = make_record()
        signatures = {
            "missing": self._failure_signature(None, OWNER),
            "wrong_owner": self._failure_signature(record, OTHER),
            "no_uid": self._failure_signature(record, None),
            "empty_uid": self._failure_signature(record, ""),
            "bad_type": self._failure_signature(record, 123),
        }
        self.assertEqual(len(set(signatures.values())), 1, signatures)

    def test_error_does_not_leak_identifiers(self):
        with self.assertRaises(CaseNotFoundError) as ctx:
            authorize_owner_access(make_record(), "attacker-uid-XYZ")
        text = str(ctx.exception) + repr(ctx.exception)
        for secret in ("attacker-uid-XYZ", OWNER, CASE_ID, QUESTION):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, text)

    def test_error_message_is_fixed(self):
        self.assertEqual(str(CaseNotFoundError()), "Case not found.")


class OwnerViewTests(unittest.TestCase):
    def test_owner_sees_exactly_the_allow_listed_fields(self):
        view = owner_view(make_record(), OWNER)
        self.assertEqual(set(view), set(OWNER_VISIBLE_FIELDS))
        self.assertEqual(
            set(OWNER_VISIBLE_FIELDS),
            {
                "case_id", "status", "language", "trigger",
                "emergency_flag", "created_at", "updated_at",
            },
        )

    def test_private_data_is_never_exposed(self):
        view = owner_view(make_record(), OWNER)
        text = json.dumps(view)
        for private_value in (OWNER, QUESTION, CONSENT_VERSION):
            with self.subTest(value=private_value):
                self.assertNotIn(private_value, text)
        for private_key in (
            "owner_uid", "question_text", "consent", "retention", "schema_version",
        ):
            with self.subTest(key=private_key):
                self.assertNotIn(private_key, view)

    def test_view_is_json_serialisable_with_plain_values(self):
        view = owner_view(make_record(emergency_flag=True), OWNER)
        json.dumps(view)  # must not raise
        self.assertEqual(view["case_id"], CASE_ID)
        self.assertEqual(view["status"], "submitted")
        self.assertEqual(view["language"], "en")
        self.assertEqual(view["trigger"], "user_requested")
        self.assertIs(view["emergency_flag"], True)

    def test_non_owner_cannot_get_a_view(self):
        with self.assertRaises(CaseNotFoundError):
            owner_view(make_record(), OTHER)

    def test_missing_case_cannot_get_a_view(self):
        with self.assertRaises(CaseNotFoundError):
            owner_view(None, OWNER)

    def test_terminal_cases_remain_visible_to_owner_only(self):
        for status in (CaseStatus.CLOSED, CaseStatus.CLOSED_NO_REVIEW):
            with self.subTest(status=status.value):
                record = make_record(status=status)
                self.assertEqual(owner_view(record, OWNER)["status"], status.value)
                with self.assertRaises(CaseNotFoundError):
                    owner_view(record, OTHER)

    def test_two_owners_only_see_their_own_cases(self):
        a = make_record(case_id="a" * 32, owner_uid="user-A")
        b = make_record(case_id="b" * 32, owner_uid="user-B")
        self.assertEqual(owner_view(a, "user-A")["case_id"], "a" * 32)
        self.assertEqual(owner_view(b, "user-B")["case_id"], "b" * 32)
        with self.assertRaises(CaseNotFoundError):
            owner_view(a, "user-B")
        with self.assertRaises(CaseNotFoundError):
            owner_view(b, "user-A")

    def test_allow_list_drift_fails_loudly(self):
        # If the allow-list and CaseResponse disagree, nothing is returned.
        with mock.patch.object(
            security, "OWNER_VISIBLE_FIELDS", frozenset({"case_id"})
        ):
            with self.assertRaises(RuntimeError):
                owner_view(make_record(), OWNER)

    def test_authorization_happens_before_the_allow_list_check(self):
        # A non-owner must get CaseNotFoundError, never RuntimeError.
        with mock.patch.object(
            security, "OWNER_VISIBLE_FIELDS", frozenset({"case_id"})
        ):
            with self.assertRaises(CaseNotFoundError):
                owner_view(make_record(), OTHER)


class ModuleBoundaryTests(unittest.TestCase):
    def test_module_imports_no_external_services(self):
        tree = ast.parse(inspect.getsource(security))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {
            "firebase_admin", "firebase", "google", "fastapi",
            "starlette", "chromadb", "requests", "httpx",
        }
        self.assertFalse(imported & forbidden, imported & forbidden)


if __name__ == "__main__":
    unittest.main()
