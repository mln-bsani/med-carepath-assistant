"""Tests for app.cases.cleanup (fakes only). Run from backend/:
    python3 -m unittest tests.test_case_cleanup -v
"""
import copy
import unittest
from datetime import datetime, timedelta, timezone

from app.cases.cleanup import CleanupError, cleanup_expired_cases
from app.core.project_guard import (
    ENV_ALLOWED_PROJECT, ENV_ENVIRONMENT, ProjectIsolationError,
)

UTC = timezone.utc
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
ENV = {ENV_ENVIRONMENT: "development", ENV_ALLOWED_PROJECT: "dev-project-test"}
SECRET = "SECRET-DETAIL"
UID = "uid-PRIVATE-999"
TEXT = "PRIVATE-QUESTION-TEXT"


def doc(expires, approved=True, version="r-test"):
    return {
        "owner_uid": UID,
        "question_text": TEXT,
        "retention": {
            "policy_approved": approved,
            "policy_version": version,
            "expires_at": expires,
        },
    }


def path_value(data, path):
    cur = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


class Ref:
    def __init__(self, client, collection_name, doc_id):
        self.client, self.collection_name, self.id = client, collection_name, doc_id

    @property
    def store(self):
        return self.client.collection_store(self.collection_name)

    def delete(self):
        if self.id in self.client.delete_fail:
            raise RuntimeError(SECRET)
        self.store.pop(self.id, None)


class Snap:
    def __init__(self, client, collection_name, doc_id, data):
        self.id, self._data = doc_id, data
        self.reference = Ref(client, collection_name, doc_id)

    def to_dict(self):
        return copy.deepcopy(self._data)


class Query:
    def __init__(self, client, collection_name, flt=None, max_items=None):
        self.client, self.collection_name, self.flt, self.max = client, collection_name, flt, max_items

    def where(self, field, op, value):
        assert op == "<="
        return Query(self.client, self.collection_name, (field, value), self.max)

    def limit(self, n):
        return Query(self.client, self.collection_name, self.flt, n)

    def stream(self):
        if self.client.query_fail:
            raise RuntimeError(SECRET)
        rows = []
        for doc_id, data in list(self.client.collection_store(self.collection_name).items()):
            if self.client.ignore_filter:
                ok = True
            else:
                value = path_value(data, self.flt[0])
                ok = value is not None and value <= self.flt[1]
            if ok:
                rows.append(Snap(self.client, self.collection_name, doc_id, data))
        return iter(rows[: self.max] if self.max is not None else rows)


class Client:
    def __init__(self, project="dev-project-test"):
        self.project = project
        self.store = {}
        self.related = {}
        self.delete_fail = set()
        self.query_fail = False
        self.ignore_filter = False
        self.collection_calls = 0

    def collection_store(self, name):
        return self.store if name == "cases" else self.related.setdefault(name, {})

    def collection(self, name):
        self.collection_calls += 1
        return Query(self, name)


def run(client, **kw):
    kw.setdefault("environ", ENV)
    return cleanup_expired_cases(lambda: client, NOW, **kw)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.c = Client()
        self.c.store = {
            "expired": doc(NOW - timedelta(days=1)),
            "boundary": doc(NOW),
            "future": doc(NOW + timedelta(seconds=1)),
            "unapproved": doc(NOW - timedelta(days=5), approved=False),
            "no_expiry": doc(None),
        }

    def test_dry_run_is_default_and_deletes_nothing(self):
        before = set(self.c.store)
        result = run(self.c)
        self.assertTrue(result.dry_run)
        self.assertEqual(set(self.c.store), before)
        self.assertEqual(result.deleted, 0)
        self.assertEqual(result.would_delete, 2)

    def test_real_run_deletes_only_expired_approved_records(self):
        result = run(self.c, dry_run=False)
        self.assertEqual(set(self.c.store), {"future", "unapproved", "no_expiry"})
        self.assertEqual(result.deleted, 2)
        self.assertEqual(result.failed, 0)

    def test_boundary_timestamp_counts_as_expired(self):
        run(self.c, dry_run=False)
        self.assertNotIn("boundary", self.c.store)
        self.assertIn("future", self.c.store)

    def test_idempotent(self):
        run(self.c, dry_run=False)
        second = run(self.c, dry_run=False)
        self.assertEqual((second.deleted, second.would_delete, second.failed), (0, 0, 0))
        self.assertEqual(set(self.c.store), {"future", "unapproved", "no_expiry"})

    def test_local_recheck_protects_if_query_returns_everything(self):
        self.c.ignore_filter = True
        result = run(self.c, dry_run=False)
        self.assertEqual(set(self.c.store), {"future", "unapproved", "no_expiry"})
        self.assertEqual(result.deleted, 2)
        self.assertEqual(result.skipped, 3)

    def test_policy_approved_must_be_exactly_true(self):
        for value in ("true", 1, None, "yes"):
            with self.subTest(value=repr(value)):
                self.c.store = {"x": doc(NOW - timedelta(days=9), approved=value)}
                run(self.c, dry_run=False)
                self.assertIn("x", self.c.store)

    def test_policy_version_is_required_for_deletion(self):
        for version in (None, "", "   ", 5, ["r"]):
            with self.subTest(version=repr(version)):
                self.c.store = {"x": doc(NOW - timedelta(days=9), version=version)}
                result = run(self.c, dry_run=False)
                self.assertIn("x", self.c.store)
                self.assertEqual(result.deleted, 0)

    def test_malformed_documents_are_skipped_not_deleted(self):
        self.c.store = {
            "a": {"retention": "oops"},
            "b": {},
            "c": {"retention": {"policy_approved": True, "policy_version": "r", "expires_at": "2020-01-01"}},
            "d": "not a dict",
        }
        self.c.ignore_filter = True
        result = run(self.c, dry_run=False)
        self.assertEqual(len(self.c.store), 4)
        self.assertEqual(result.skipped, 4)

    def test_batch_limit(self):
        self.c.store = {f"e{i}": doc(NOW - timedelta(days=1)) for i in range(5)}
        result = run(self.c, dry_run=False, batch_limit=2)
        self.assertEqual(result.deleted, 2)
        self.assertEqual(len(self.c.store), 3)

    def test_repeated_bounded_runs_converge_predictably(self):
        self.c.store = {f"e{i}": doc(NOW - timedelta(days=1)) for i in range(5)}
        seen = []
        for _ in range(4):
            result = run(self.c, dry_run=False, batch_limit=2)
            seen.append((result.scanned, result.deleted, result.batch_full))
        self.assertEqual(seen, [(2, 2, True), (2, 2, True), (1, 1, False), (0, 0, False)])
        self.assertEqual(self.c.store, {})

    def test_batch_full_means_more_may_remain_even_when_nothing_does(self):
        self.c.store = {f"e{i}": doc(NOW - timedelta(days=1)) for i in range(2)}
        first = run(self.c, dry_run=False, batch_limit=2)
        self.assertTrue(first.batch_full)
        self.assertFalse(run(self.c, dry_run=False, batch_limit=2).batch_full)

    def test_ineligible_expired_records_can_stall_a_batch_but_are_never_deleted(self):
        self.c.store = {
            "u1": doc(NOW - timedelta(days=3), approved=False),
            "u2": doc(NOW - timedelta(days=2), approved=False),
            "e": doc(NOW - timedelta(days=1)),
        }
        result = run(self.c, dry_run=False, batch_limit=2)
        self.assertEqual((result.scanned, result.deleted, result.skipped), (2, 0, 2))
        self.assertTrue(result.batch_full)
        self.assertEqual(set(self.c.store), {"u1", "u2", "e"})

    def test_delete_failure_is_counted_and_run_continues(self):
        self.c.delete_fail = {"expired"}
        with self.assertLogs("app.cases.cleanup", level="WARNING") as logs:
            result = run(self.c, dry_run=False)
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.deleted, 1)
        self.assertIn("expired", self.c.store)
        self.assertNotIn(SECRET, "\n".join(logs.output))

    def test_query_failure_raises_safe_error(self):
        self.c.query_fail = True
        with self.assertLogs("app.cases.cleanup", level="WARNING") as logs:
            with self.assertRaises(CleanupError) as ctx:
                run(self.c, dry_run=False)
        self.assertNotIn(SECRET, str(ctx.exception) + "\n".join(logs.output))
        self.assertIsNone(ctx.exception.__context__)
        self.assertEqual(len(self.c.store), 5)

    def test_client_factory_failure_raises_safe_error(self):
        def boom():
            raise RuntimeError(SECRET)

        with self.assertLogs("app.cases.cleanup", level="WARNING"):
            with self.assertRaises(CleanupError) as ctx:
                cleanup_expired_cases(boom, NOW, environ=ENV)
        self.assertNotIn(SECRET, str(ctx.exception))
        self.assertIsNone(ctx.exception.__context__)


class IsolationTests(unittest.TestCase):
    def test_wrong_or_missing_project_never_touches_collection(self):
        for project in ("prod-project-SECRET", None, ""):
            with self.subTest(project=repr(project)):
                c = Client(project)
                c.store = {"expired": doc(NOW - timedelta(days=1))}
                with self.assertRaises(ProjectIsolationError):
                    run(c, dry_run=False)
                self.assertEqual(c.collection_calls, 0)
                self.assertIn("expired", c.store)

    def test_missing_development_config_never_touches_collection(self):
        for env in (
            {},
            {ENV_ENVIRONMENT: "development"},
            {ENV_ALLOWED_PROJECT: "dev-project-test"},
            {ENV_ENVIRONMENT: "production", ENV_ALLOWED_PROJECT: "dev-project-test"},
        ):
            with self.subTest(env=sorted(env)):
                c = Client()
                c.store = {"expired": doc(NOW - timedelta(days=1))}
                with self.assertRaises(ProjectIsolationError):
                    cleanup_expired_cases(lambda: c, NOW, environ=env, dry_run=False)
                self.assertEqual(c.collection_calls, 0)
                self.assertIn("expired", c.store)

    def test_guard_is_checked_again_on_every_call(self):
        c = Client()
        c.store = {"expired": doc(NOW - timedelta(days=1))}
        run(c)
        calls_before = c.collection_calls
        c.project = "prod-project-SECRET"
        with self.assertRaises(ProjectIsolationError):
            run(c, dry_run=False)
        self.assertEqual(c.collection_calls, calls_before)
        self.assertIn("expired", c.store)


class InputAndPrivacyTests(unittest.TestCase):
    def test_invalid_arguments(self):
        c = Client()
        with self.assertRaises(ValueError):
            cleanup_expired_cases(lambda: c, datetime(2026, 1, 1), environ=ENV)
        for bad in (0, -1, 501, True, "5", None):
            with self.subTest(limit=repr(bad)):
                with self.assertRaises(ValueError):
                    run(c, batch_limit=bad)
        for bad in (0, 1, "yes", None):
            with self.subTest(dry_run=repr(bad)):
                with self.assertRaises(ValueError):
                    run(c, dry_run=bad)
        self.assertEqual(c.collection_calls, 0)

    def test_logs_contain_counts_only(self):
        c = Client()
        c.store = {"case-id-PRIVATE": doc(NOW - timedelta(days=1))}
        with self.assertLogs("app.cases.cleanup", level="INFO") as logs:
            run(c, dry_run=False)
        text = "\n".join(logs.output)
        for private in (UID, TEXT, "case-id-PRIVATE", "dev-project-test"):
            self.assertNotIn(private, text)
        self.assertIn("deleted=1", text)


if __name__ == "__main__":
    unittest.main()
