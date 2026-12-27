"""Unit tests for backend/app/cases/repository.py.

Uses in-memory fakes only: no Firestore, no Firebase credentials, no network.

Run from the backend/ directory:
    python3 -m unittest tests.test_case_repository -v
"""

import ast
import copy
import inspect
import json
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from enum import Enum
from unittest import mock

import app.cases.repository as repository
from app.cases.repository import (
    AUDIT_COLLECTION_NAME,
    CaseAlreadyExistsError,
    CaseRecordInvalidError,
    CaseRepositoryError,
    FirestoreCaseRepository,
    OwnerMismatchError,
    document_to_record,
    record_to_document,
)
from app.cases.schemas import CaseLanguage, CaseRecord, EscalationTrigger
from app.cases.security import OWNER_VISIBLE_FIELDS, CaseNotFoundError
from app.cases.status import CaseStatus

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
T2 = T0 + timedelta(minutes=10)
CASE_ID = "c" * 32
OWNER = "owner-uid-AAA"
OTHER = "other-uid-BBB"
QUESTION = "PRIVATE-QUESTION-TEXT about a blood test."
CONSENT_VERSION = "private-consent-v0"
SECRET = "SECRET-FIRESTORE-DETAIL projects/x/databases/y"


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
        "retention": {"policy_approved": True, "policy_version": "test-retention-v1",
                      "expires_at": T0 + timedelta(days=30)},
        "created_at": T0,
        "updated_at": T0,
    }
    data.update(overrides)
    return CaseRecord(**data)


# --- Fakes (no Firestore, no credentials) ----------------------------------


class AlreadyExists(Exception):
    """Class name matches google.api_core.exceptions.AlreadyExists on purpose."""


class FakeSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return None if self._data is None else copy.deepcopy(self._data)


class FakeDocument:
    def __init__(self, client, collection_name, doc_id):
        self._client = client
        self._collection_name = collection_name
        self._id = doc_id

    @property
    def store(self):
        return self._client.collection_store(self._collection_name)

    def create(self, data):
        self._client.touch()
        if self._id in self.store:
            raise AlreadyExists("already there")
        self.store[self._id] = copy.deepcopy(data)

    def get(self):
        self._client.touch()
        return FakeSnapshot(self._id, self.store.get(self._id))


class FakeBatch:
    def __init__(self, client):
        self._client = client
        self._writes = []

    def create(self, reference, data):
        self._writes.append((reference, copy.deepcopy(data)))

    def commit(self):
        self._client.touch()
        for reference, _ in self._writes:
            if reference._id in reference.store:
                raise AlreadyExists("already there")
        for reference, data in self._writes:
            reference.store[reference._id] = data


class FakeQuery:
    def __init__(self, client, collection_name, filters=(), max_items=None):
        self._client = client
        self._collection_name = collection_name
        self._filters = filters
        self._max = max_items

    def where(self, field, op, value):
        assert op == "=="
        return FakeQuery(self._client, self._collection_name, self._filters + ((field, value),), self._max)

    def limit(self, count):
        return FakeQuery(self._client, self._collection_name, self._filters, count)

    def stream(self):
        self._client.touch()
        rows = []
        for doc_id, data in self._client.collection_store(self._collection_name).items():
            matches = all(
                isinstance(data, dict) and data.get(f) == v for f, v in self._filters
            )
            if self._client.ignore_filters or matches:
                rows.append(FakeSnapshot(doc_id, data))
        if self._max is not None:
            rows = rows[: self._max]
        return iter(rows)


class FakeCollection(FakeQuery):
    def document(self, doc_id):
        return FakeDocument(self._client, self._collection_name, doc_id)


class FakeClient:
    def __init__(self, fail_with=None, ignore_filters=False):
        self.store = {}
        self.related = {}
        self.fail_with = fail_with
        self.ignore_filters = ignore_filters
        self.collection_names = []

    def collection_store(self, name):
        return self.store if name == "cases" else self.related.setdefault(name, {})

    def touch(self):
        if self.fail_with is not None:
            raise self.fail_with

    def collection(self, name):
        self.collection_names.append(name)
        self.touch()
        return FakeCollection(self, name)

    def batch(self):
        return FakeBatch(self)


def make_repo(client):
    return FirestoreCaseRepository.for_tests(
        client_factory=lambda: client,
        clock=lambda: T0,
    )


def contains_enum(value):
    if isinstance(value, Enum):
        return True
    if isinstance(value, dict):
        return any(contains_enum(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(contains_enum(v) for v in value)
    return False


class SafeErrorMixin:
    def assert_safe_error(self, exc):
        text = str(exc) + repr(exc)
        for private in (SECRET, QUESTION, OWNER, OTHER, CASE_ID, CONSENT_VERSION):
            self.assertNotIn(private, text)
        self.assertIsNone(exc.__cause__)


# --- Create ----------------------------------------------------------------


class CreateTests(SafeErrorMixin, unittest.TestCase):
    def test_successful_creation_returns_allow_listed_view(self):
        client = FakeClient()
        view = make_repo(client).create_case(make_record(), OWNER)
        self.assertEqual(set(view), set(OWNER_VISIBLE_FIELDS))
        self.assertEqual(view["case_id"], CASE_ID)
        self.assertEqual(view["status"], "submitted")
        self.assertEqual(list(client.store), [CASE_ID])
        self.assertEqual(set(client.collection_names), {"cases", AUDIT_COLLECTION_NAME})

    def test_submission_audit_is_written_with_case_in_one_batch(self):
        client = FakeClient()
        make_repo(client).create_case(make_record(), OWNER)
        event = client.related[AUDIT_COLLECTION_NAME][f"{CASE_ID}_submitted"]
        self.assertEqual(event["case_id"], CASE_ID)
        self.assertEqual(event["actor_uid"], OWNER)
        self.assertEqual(event["actor_role"], "owner")
        self.assertEqual(event["action"], "case_submitted")
        self.assertIsNone(event["from_status"])
        self.assertEqual(event["to_status"], "submitted")
        self.assertEqual(event["consent_version"], CONSENT_VERSION)
        self.assertEqual(event["retention_policy_version"], "test-retention-v1")
        self.assertEqual(event["expires_at"], T0 + timedelta(days=30))

    def test_response_never_contains_private_data(self):
        view = make_repo(FakeClient()).create_case(make_record(), OWNER)
        text = json.dumps(view)
        for private in (OWNER, QUESTION, CONSENT_VERSION):
            self.assertNotIn(private, text)
        for key in ("owner_uid", "question_text", "consent", "retention",
                    "schema_version"):
            self.assertNotIn(key, view)

    def test_stored_document_uses_plain_types(self):
        client = FakeClient()
        make_repo(client).create_case(make_record(), OWNER)
        doc = client.store[CASE_ID]
        self.assertIs(type(doc["status"]), str)
        self.assertIs(type(doc["language"]), str)
        self.assertIs(type(doc["trigger"]), str)
        self.assertFalse(contains_enum(doc))
        self.assertEqual(doc["status"], "submitted")

    def test_timestamps_stay_timezone_aware_and_schema_version_preserved(self):
        client = FakeClient()
        record = make_record(schema_version=2, created_at=T0, updated_at=T1)
        make_repo(client).create_case(record, OWNER)
        doc = client.store[CASE_ID]
        self.assertIsNotNone(doc["created_at"].utcoffset())
        self.assertEqual(doc["created_at"], T0)
        self.assertEqual(doc["updated_at"], T1)
        self.assertIsNotNone(doc["consent"]["recorded_at"].utcoffset())
        self.assertIs(type(doc["schema_version"]), int)
        self.assertEqual(doc["schema_version"], 2)

    def test_round_trip_preserves_the_whole_record(self):
        client = FakeClient()
        record = make_record(schema_version=3, created_at=T0, updated_at=T2,
                             emergency_flag=True)
        make_repo(client).create_case(record, OWNER)
        self.assertEqual(document_to_record(CASE_ID, client.store[CASE_ID]), record)

    def test_existing_case_is_never_overwritten(self):
        client = FakeClient()
        repo = make_repo(client)
        repo.create_case(make_record(), OWNER)
        before = copy.deepcopy(client.store)
        with self.assertRaises(CaseAlreadyExistsError) as ctx:
            repo.create_case(make_record(question_text="different"), OWNER)
        self.assertEqual(client.store, before)
        self.assert_safe_error(ctx.exception)

    def test_record_owner_must_match_authenticated_uid(self):
        client = FakeClient()
        with self.assertRaises(OwnerMismatchError) as ctx:
            make_repo(client).create_case(make_record(), OTHER)
        self.assertEqual(client.store, {})
        self.assert_safe_error(ctx.exception)

    def test_invalid_authenticated_uid_is_rejected(self):
        client = FakeClient()
        for bad in (None, "", 5, "u" * 129):
            with self.subTest(uid=repr(bad)):
                with self.assertRaises(OwnerMismatchError):
                    make_repo(client).create_case(make_record(), bad)
        self.assertEqual(client.store, {})

    def test_new_cases_must_start_as_submitted(self):
        client = FakeClient()
        for status in CaseStatus:
            if status is CaseStatus.SUBMITTED:
                continue
            with self.subTest(status=status.value):
                with self.assertRaises(ValueError):
                    make_repo(client).create_case(make_record(status=status), OWNER)
        self.assertEqual(client.store, {})

    def test_non_record_input_is_rejected(self):
        client = FakeClient()
        for bad in (None, {}, {"owner_uid": OWNER}, "record"):
            with self.subTest(record=repr(bad)):
                with self.assertRaises(TypeError):
                    make_repo(client).create_case(bad, OWNER)
        self.assertEqual(client.store, {})

    def test_firestore_failure_is_safe(self):
        client = FakeClient(fail_with=RuntimeError(SECRET))
        with self.assertLogs("app.cases.repository", level="WARNING") as logs:
            with self.assertRaises(CaseRepositoryError) as ctx:
                make_repo(client).create_case(make_record(), OWNER)
        self.assert_safe_error(ctx.exception)
        self.assertEqual(str(ctx.exception), "Case storage is unavailable.")
        log_text = "\n".join(logs.output)
        for private in (SECRET, QUESTION, OWNER, CASE_ID):
            self.assertNotIn(private, log_text)


# --- Get -------------------------------------------------------------------


class GetTests(SafeErrorMixin, unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.repo = make_repo(self.client)
        self.repo.create_case(make_record(), OWNER)

    def _signature(self, case_id, uid):
        try:
            self.repo.get_case_for_owner(case_id, uid)
        except Exception as exc:  # noqa: BLE001 - signature comparison only
            return (type(exc), exc.args, str(exc))
        self.fail("Expected access to be denied.")

    def test_owner_can_retrieve_own_case(self):
        view = self.repo.get_case_for_owner(CASE_ID, OWNER)
        self.assertEqual(set(view), set(OWNER_VISIBLE_FIELDS))
        self.assertEqual(view["case_id"], CASE_ID)
        self.assertEqual(view["created_at"], T0.isoformat().replace("+00:00", "Z"))

    def test_view_hides_private_fields(self):
        view = self.repo.get_case_for_owner(CASE_ID, OWNER)
        text = json.dumps(view)
        for private in (OWNER, QUESTION, CONSENT_VERSION):
            self.assertNotIn(private, text)
        for key in ("owner_uid", "question_text", "consent", "retention"):
            self.assertNotIn(key, view)

    def test_missing_case_raises_not_found(self):
        with self.assertRaises(CaseNotFoundError):
            self.repo.get_case_for_owner("m" * 32, OWNER)

    def test_non_owner_is_denied(self):
        with self.assertRaises(CaseNotFoundError):
            self.repo.get_case_for_owner(CASE_ID, OTHER)

    def test_reviewer_like_uids_are_denied(self):
        for uid in ("reviewer", "admin", "reviewer-uid-1", "system"):
            with self.subTest(uid=uid):
                with self.assertRaises(CaseNotFoundError):
                    self.repo.get_case_for_owner(CASE_ID, uid)

    def test_missing_and_foreign_cases_look_identical(self):
        missing = self._signature("m" * 32, OWNER)
        foreign = self._signature(CASE_ID, OTHER)
        bad_id = self._signature("a/b" + "c" * 30, OWNER)
        self.assertEqual(missing, foreign)
        self.assertEqual(missing, bad_id)

    def test_malformed_case_ids_never_reach_firestore(self):
        before = len(self.client.collection_names)
        bad_ids = ["", "short", "a/b" + "c" * 30, "../" + "c" * 30, "a" * 65,
                   "a" * 32 + "\n", "has space" + "a" * 20, None, 5, b"c" * 32]
        for bad in bad_ids:
            with self.subTest(case_id=repr(bad)):
                with self.assertRaises(CaseNotFoundError):
                    self.repo.get_case_for_owner(bad, OWNER)
        self.assertEqual(len(self.client.collection_names), before)

    def test_invalid_uid_never_reaches_firestore(self):
        before = len(self.client.collection_names)
        for bad in (None, "", 5, "u" * 129, True):
            with self.subTest(uid=repr(bad)):
                with self.assertRaises(CaseNotFoundError):
                    self.repo.get_case_for_owner(CASE_ID, bad)
        self.assertEqual(len(self.client.collection_names), before)

    def test_firestore_failure_is_safe(self):
        client = FakeClient(fail_with=RuntimeError(SECRET))
        with self.assertLogs("app.cases.repository", level="WARNING") as logs:
            with self.assertRaises(CaseRepositoryError) as ctx:
                make_repo(client).get_case_for_owner(CASE_ID, OWNER)
        self.assert_safe_error(ctx.exception)
        log_text = "\n".join(logs.output)
        for private in (SECRET, OWNER, CASE_ID):
            self.assertNotIn(private, log_text)

    def test_client_factory_failure_is_safe(self):
        def broken_factory():
            raise RuntimeError(SECRET)

        repo = FirestoreCaseRepository.for_tests(client_factory=broken_factory)
        with self.assertLogs("app.cases.repository", level="WARNING"):
            with self.assertRaises(CaseRepositoryError) as ctx:
                repo.get_case_for_owner(CASE_ID, OWNER)
        self.assert_safe_error(ctx.exception)

    def test_timestamp_subclasses_from_firestore_are_accepted(self):
        class FsDatetime(datetime):
            """Stands in for Firestore's datetime subclass."""

        doc = record_to_document(make_record())
        doc["created_at"] = FsDatetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        doc["updated_at"] = FsDatetime(2026, 1, 1, 12, 5, tzinfo=UTC)
        self.client.store[CASE_ID] = doc
        view = self.repo.get_case_for_owner(CASE_ID, OWNER)
        self.assertEqual(view["case_id"], CASE_ID)


class InvalidStoredRecordTests(SafeErrorMixin, unittest.TestCase):
    @staticmethod
    def corrupt_documents():
        good = record_to_document(make_record())
        variants = {}

        doc = dict(good)
        del doc["question_text"]
        variants["missing_field"] = (CASE_ID, doc)

        doc = dict(good)
        doc["name"] = "A Person"
        variants["extra_field"] = (CASE_ID, doc)

        doc = dict(good)
        doc["created_at"] = datetime(2026, 1, 1, 12, 0)  # naive
        variants["naive_datetime"] = (CASE_ID, doc)

        doc = dict(good)
        doc["status"] = "reopened"
        variants["unknown_status"] = (CASE_ID, doc)

        doc = dict(good)
        doc["schema_version"] = True
        variants["boolean_schema_version"] = (CASE_ID, doc)

        variants["id_mismatch"] = ("d" * 32, dict(good))
        return variants

    def test_owner_gets_generic_invalid_error(self):
        for name, (doc_id, data) in self.corrupt_documents().items():
            with self.subTest(case=name):
                client = FakeClient()
                client.store[doc_id] = data
                with self.assertRaises(CaseRecordInvalidError) as ctx:
                    make_repo(client).get_case_for_owner(doc_id, OWNER)
                self.assert_safe_error(ctx.exception)

    def test_non_owner_cannot_tell_a_corrupt_case_exists(self):
        for name, (doc_id, data) in self.corrupt_documents().items():
            with self.subTest(case=name):
                client = FakeClient()
                client.store[doc_id] = data
                with self.assertRaises(CaseNotFoundError):
                    make_repo(client).get_case_for_owner(doc_id, OTHER)

    def test_non_dict_document_looks_not_found(self):
        client = FakeClient()
        client.store[CASE_ID] = ["not", "a", "dict"]
        with self.assertRaises(CaseNotFoundError):
            make_repo(client).get_case_for_owner(CASE_ID, OWNER)

    def test_document_to_record_rejects_bad_input_safely(self):
        for bad in (None, [], "x", 5):
            with self.subTest(data=repr(bad)):
                with self.assertRaises(CaseRecordInvalidError):
                    document_to_record(CASE_ID, bad)


# --- List ------------------------------------------------------------------


class ListTests(SafeErrorMixin, unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.repo = make_repo(self.client)

    def add(self, case_char, uid, created=T0):
        record = make_record(case_id=case_char * 32, owner_uid=uid,
                             created_at=created, updated_at=created)
        self.repo.create_case(record, uid)
        return record

    def test_returns_only_the_owners_cases(self):
        self.add("a", OWNER)
        self.add("b", OWNER)
        self.add("c", OTHER)
        ids = {v["case_id"] for v in self.repo.list_cases_for_owner(OWNER)}
        self.assertEqual(ids, {"a" * 32, "b" * 32})
        other_ids = {v["case_id"] for v in self.repo.list_cases_for_owner(OTHER)}
        self.assertEqual(other_ids, {"c" * 32})

    def test_results_are_newest_first(self):
        self.add("a", OWNER, created=T0)
        self.add("b", OWNER, created=T2)
        self.add("c", OWNER, created=T1)
        ids = [v["case_id"] for v in self.repo.list_cases_for_owner(OWNER)]
        self.assertEqual(ids, ["b" * 32, "c" * 32, "a" * 32])

    def test_views_are_allow_listed_and_private_data_is_hidden(self):
        self.add("a", OWNER)
        views = self.repo.list_cases_for_owner(OWNER)
        self.assertEqual(len(views), 1)
        self.assertEqual(set(views[0]), set(OWNER_VISIBLE_FIELDS))
        text = json.dumps(views)
        for private in (OWNER, QUESTION, CONSENT_VERSION):
            self.assertNotIn(private, text)

    def test_reviewer_like_uid_sees_nothing(self):
        self.add("a", OWNER)
        for uid in ("reviewer", "admin", "system"):
            with self.subTest(uid=uid):
                self.assertEqual(self.repo.list_cases_for_owner(uid), [])

    def test_owner_with_no_cases_gets_empty_list(self):
        self.assertEqual(self.repo.list_cases_for_owner(OWNER), [])

    def test_invalid_uid_never_reaches_firestore(self):
        before = len(self.client.collection_names)
        for bad in (None, "", 5, "u" * 129, True):
            with self.subTest(uid=repr(bad)):
                with self.assertRaises(CaseNotFoundError):
                    self.repo.list_cases_for_owner(bad)
        self.assertEqual(len(self.client.collection_names), before)

    def test_invalid_limits_are_rejected(self):
        for bad in (0, -1, 51, True, False, "5", None, 1.5):
            with self.subTest(limit=repr(bad)):
                with self.assertRaises(ValueError):
                    self.repo.list_cases_for_owner(OWNER, limit=bad)

    def test_limit_is_respected(self):
        self.add("a", OWNER)
        self.add("b", OWNER)
        self.add("c", OWNER)
        self.assertEqual(len(self.repo.list_cases_for_owner(OWNER, limit=2)), 2)

    def test_corrupt_documents_are_skipped_and_logged_safely(self):
        self.add("a", OWNER)
        bad = record_to_document(make_record(case_id="b" * 32))
        del bad["question_text"]
        self.client.store["b" * 32] = bad
        with self.assertLogs("app.cases.repository", level="WARNING") as logs:
            views = self.repo.list_cases_for_owner(OWNER)
        self.assertEqual([v["case_id"] for v in views], ["a" * 32])
        log_text = "\n".join(logs.output)
        for private in (QUESTION, OWNER, "b" * 32):
            self.assertNotIn(private, log_text)

    def test_foreign_documents_are_excluded_even_if_the_query_misbehaves(self):
        client = FakeClient(ignore_filters=True)
        mine = make_record(case_id="a" * 32, owner_uid=OWNER)
        theirs = make_record(case_id="b" * 32, owner_uid=OTHER)
        client.store["a" * 32] = record_to_document(mine)
        client.store["b" * 32] = record_to_document(theirs)
        with self.assertLogs("app.cases.repository", level="WARNING"):
            views = make_repo(client).list_cases_for_owner(OWNER)
        self.assertEqual([v["case_id"] for v in views], ["a" * 32])

    def test_firestore_failure_is_safe(self):
        client = FakeClient(fail_with=RuntimeError(SECRET))
        with self.assertLogs("app.cases.repository", level="WARNING") as logs:
            with self.assertRaises(CaseRepositoryError) as ctx:
                make_repo(client).list_cases_for_owner(OWNER)
        self.assert_safe_error(ctx.exception)
        self.assertNotIn(SECRET, "\n".join(logs.output))


# --- Wiring and boundaries -------------------------------------------------


class WiringAndBoundaryTests(unittest.TestCase):
    def test_default_client_comes_from_existing_firebase_module(self):
        client = FakeClient()
        fake_module = types.ModuleType("app.core.firebase")
        client.project = "dev-project-test"  # the default path is project-guarded
        guard_env = {
            "MCPA_CASE_ENVIRONMENT": "development",
            "MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID": "dev-project-test",
        }
        fake_module.get_firestore_client = mock.Mock(return_value=client)
        with mock.patch.dict(sys.modules, {"app.core.firebase": fake_module}), \
                mock.patch.dict("os.environ", guard_env):
            repo = FirestoreCaseRepository(clock=lambda: T0)
            fake_module.get_firestore_client.assert_not_called()
            repo.create_case(make_record(), OWNER)
            view = repo.get_case_for_owner(CASE_ID, OWNER)
        self.assertEqual(view["case_id"], CASE_ID)
        self.assertTrue(fake_module.get_firestore_client.called)
        self.assertIn(CASE_ID, client.store)

    def test_no_top_level_firebase_or_google_imports(self):
        tree = ast.parse(inspect.getsource(repository))
        top_level = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_level.add(node.module)
        for name in top_level:
            with self.subTest(module=name):
                self.assertFalse(name.startswith(("firebase", "google", "fastapi")))
                self.assertNotEqual(name, "app.core.firebase")

    def test_module_never_sets_up_firebase_itself(self):
        source = inspect.getsource(repository)
        self.assertNotIn("initialize_app", source)
        self.assertNotIn("credentials", source)

    def test_error_messages_are_fixed(self):
        self.assertEqual(str(CaseRepositoryError()), "Case storage is unavailable.")
        self.assertEqual(str(CaseRecordInvalidError()), "Stored case record is invalid.")
        self.assertEqual(str(CaseAlreadyExistsError()), "Case already exists.")
        self.assertEqual(
            str(OwnerMismatchError()),
            "Case owner does not match the authenticated user.",
        )


if __name__ == "__main__":
    unittest.main()
