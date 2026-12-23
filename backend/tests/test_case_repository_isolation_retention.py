"""Guard-call and read-side retention behaviour of the case repository.

Fakes only. Run from backend/:
    python3 -m unittest tests.test_case_repository_isolation_retention -v
"""
import copy
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app.cases.repository import (
    CaseRecordInvalidError, CaseRepositoryError, FirestoreCaseRepository,
    record_to_document,
)
from app.cases.security import CaseNotFoundError
from app.core.project_guard import ProjectIsolationError
from tests.case_repo_fakes import CREATED, NOW, OTHER, OWNER, Client, make_record


def signature(exc):
    return (type(exc), exc.args, str(exc))


class GuardCallTests(unittest.TestCase):
    def test_guard_runs_before_every_operation_with_the_real_client(self):
        client = Client()
        guard = mock.Mock()
        repo = FirestoreCaseRepository(
            client_factory=lambda: client, project_guard=guard, clock=lambda: NOW
        )
        record = make_record()
        repo.create_case(record, OWNER)
        repo.get_case_for_owner(record.case_id, OWNER)
        repo.list_cases_for_owner(OWNER)
        self.assertEqual(guard.call_count, 3)
        guard.assert_called_with(client)

    def test_failing_guard_blocks_all_operations_without_touching_firestore(self):
        client = Client()
        client.put(make_record())

        def deny(_client):
            raise ProjectIsolationError()

        repo = FirestoreCaseRepository(client_factory=lambda: client, project_guard=deny)
        before = copy.deepcopy(client.store)
        with self.assertLogs("app.cases.repository", level="WARNING"):
            for call in (
                lambda: repo.create_case(make_record("b"), OWNER),
                lambda: repo.get_case_for_owner("a" * 32, OWNER),
                lambda: repo.list_cases_for_owner(OWNER),
            ):
                with self.assertRaises(CaseRepositoryError) as ctx:
                    call()
                self.assertEqual(str(ctx.exception), "Case storage is unavailable.")
                self.assertIsNone(ctx.exception.__cause__)
        self.assertEqual(client.collection_calls, 0)
        self.assertEqual(client.store, before)


class RetentionOnReadTests(unittest.TestCase):
    def setUp(self):
        self.client = Client()
        self.repo = FirestoreCaseRepository.for_tests(lambda: self.client, clock=lambda: NOW)
        self.records = {
            "expired": make_record("a", NOW - timedelta(seconds=1)),
            "boundary": make_record("b", NOW),
            "future": make_record("c", NOW + timedelta(seconds=1)),
            "no_expiry": make_record("d", None),
        }
        for record in self.records.values():
            self.client.put(record)

    def test_expired_and_boundary_cases_are_not_retrievable(self):
        for name in ("expired", "boundary"):
            with self.subTest(case=name):
                with self.assertRaises(CaseNotFoundError):
                    self.repo.get_case_for_owner(self.records[name].case_id, OWNER)

    def test_unexpired_case_is_retrievable_but_missing_expiry_is_hidden(self):
        view = self.repo.get_case_for_owner(self.records["future"].case_id, OWNER)
        self.assertEqual(view["case_id"], self.records["future"].case_id)
        with self.assertRaises(CaseNotFoundError):
            self.repo.get_case_for_owner(self.records["no_expiry"].case_id, OWNER)

    def test_unapproved_retention_is_hidden_from_owner(self):
        record = self.records["no_expiry"]
        doc = record_to_document(record)
        doc["retention"] = {
            "policy_approved": False,
            "policy_version": None,
            "expires_at": None,
        }
        self.client.store[record.case_id] = doc
        with self.assertRaises(CaseNotFoundError):
            self.repo.get_case_for_owner(record.case_id, OWNER)

    def test_expired_looks_identical_to_missing_and_foreign(self):
        def sig(case_id, uid):
            try:
                self.repo.get_case_for_owner(case_id, uid)
            except CaseNotFoundError as exc:
                return signature(exc)
            self.fail("expected not found")

        expired = sig(self.records["expired"].case_id, OWNER)
        self.assertEqual(expired, sig("f" * 32, OWNER))
        self.assertEqual(expired, sig(self.records["future"].case_id, OTHER))

    def test_list_excludes_expired_cases(self):
        ids = {v["case_id"] for v in self.repo.list_cases_for_owner(OWNER)}
        self.assertEqual(ids, {self.records["future"].case_id})

    def test_expired_cases_are_not_deleted_by_reading(self):
        self.repo.list_cases_for_owner(OWNER)
        with self.assertRaises(CaseNotFoundError):
            self.repo.get_case_for_owner(self.records["expired"].case_id, OWNER)
        self.assertIn(self.records["expired"].case_id, self.client.store)

    def test_views_still_expose_no_retention_data(self):
        view = self.repo.get_case_for_owner(self.records["future"].case_id, OWNER)
        for key in ("retention", "expires_at", "owner_uid", "question_text", "consent"):
            self.assertNotIn(key, view)

    def test_malformed_expiry_is_not_hidden_or_deleted(self):
        case_id = self.records["no_expiry"].case_id
        doc = record_to_document(self.records["no_expiry"])
        doc["retention"] = {"policy_approved": False, "policy_version": None, "expires_at": "garbage"}
        self.client.store[case_id] = doc
        with self.assertRaises(CaseRecordInvalidError):
            self.repo.get_case_for_owner(case_id, OWNER)
        self.assertIn(case_id, self.client.store)

    def test_naive_or_failing_clock_hides_cases_that_have_an_expiry(self):
        def boom():
            raise RuntimeError("clock")

        for clock in (lambda: datetime(2026, 6, 1), boom):
            repo = FirestoreCaseRepository.for_tests(lambda: self.client, clock=clock)
            with self.subTest(clock=repr(clock)[:24]):
                with self.assertRaises(CaseNotFoundError):
                    repo.get_case_for_owner(self.records["future"].case_id, OWNER)
                ids = {v["case_id"] for v in repo.list_cases_for_owner(OWNER)}
                self.assertEqual(ids, set())

    def test_creation_time_is_preserved_through_storage(self):
        stored = self.client.store[self.records["no_expiry"].case_id]
        self.assertEqual(stored["created_at"], CREATED)


if __name__ == "__main__":
    unittest.main()
