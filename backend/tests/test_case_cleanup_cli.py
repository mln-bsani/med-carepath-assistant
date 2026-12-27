"""Tests for app.cases.cleanup_cli (fakes only). Run from backend/:
    python3 -m unittest tests.test_case_cleanup_cli -v
"""
import contextlib
import io
import unittest
from datetime import timedelta

from app.cases.cleanup_cli import CONFIRM_ENV, CONFIRM_VALUE, main
from tests.test_case_cleanup import ENV, NOW, UID, TEXT, Client, doc

CONFIRMED = dict(ENV, **{CONFIRM_ENV: CONFIRM_VALUE})


def run_cli(argv, client, env=ENV):
    calls = []

    def factory():
        calls.append(1)
        return client

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(argv, client_factory=factory, now=NOW, environ=env)
    return code, out.getvalue(), calls


def fresh():
    c = Client()
    c.store = {
        "expired": doc(NOW - timedelta(days=1)),
        "future": doc(NOW + timedelta(days=1)),
    }
    return c


def many(count=5):
    c = Client()
    c.store = {f"e{i}": doc(NOW - timedelta(days=1)) for i in range(count)}
    c.store["f"] = doc(NOW + timedelta(days=1))
    return c


class CliTests(unittest.TestCase):
    def test_default_is_dry_run_and_deletes_nothing(self):
        c = fresh()
        code, out, _ = run_cli([], c)
        self.assertEqual(code, 0)
        self.assertIn("DRY-RUN", out)
        self.assertIn("would_delete=1", out)
        self.assertIn("batches=1", out)
        self.assertEqual(set(c.store), {"expired", "future"})

    def test_dry_run_previews_only_the_first_batch_whatever_max_batches_says(self):
        c = many(2)
        code, out, calls = run_cli(["--batch-limit", "1", "--max-batches", "5"], c)
        self.assertEqual(code, 0)
        self.assertIn("batches=1", out)
        self.assertIn("stop=dry_run_preview_only", out)
        self.assertIn("more_may_remain=yes", out)
        self.assertEqual(len(calls), 2)  # case batch + unified related-record pass
        self.assertEqual(len(c.store), 3)

    def test_delete_without_confirmation_is_refused_before_any_client_use(self):
        c = fresh()
        code, out, calls = run_cli(["--delete"], c)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertEqual(set(c.store), {"expired", "future"})
        self.assertIn("Refused", out)

    def test_wrong_confirmation_value_is_refused(self):
        c = fresh()
        code, _, calls = run_cli(["--delete"], c, dict(ENV, **{CONFIRM_ENV: "yes"}))
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])

    def test_confirmed_delete_removes_only_expired(self):
        c = fresh()
        code, out, _ = run_cli(["--delete"], c, CONFIRMED)
        self.assertEqual(code, 0)
        self.assertIn("mode=DELETE", out)
        self.assertEqual(set(c.store), {"future"})

    def test_multiple_batches_in_one_run(self):
        c = many(5)
        code, out, calls = run_cli(["--delete", "--max-batches", "3", "--batch-limit", "2"], c, CONFIRMED)
        self.assertEqual(code, 0)
        self.assertIn("batches=3", out)
        self.assertIn("deleted=5", out)
        self.assertIn("more_may_remain=no", out)
        self.assertIn("stop=complete", out)
        self.assertEqual(len(calls), 4)  # three case batches + unified related-record pass
        self.assertEqual(set(c.store), {"f"})

    def test_batch_cap_then_continue_with_a_second_run(self):
        c = many(5)
        _, out, _ = run_cli(["--delete", "--max-batches", "2", "--batch-limit", "2"], c, CONFIRMED)
        self.assertIn("deleted=4", out)
        self.assertIn("stop=batch_cap", out)
        self.assertIn("more_may_remain=yes", out)
        self.assertIn("Run the same command again", out)
        self.assertEqual(len(c.store), 2)
        _, out2, _ = run_cli(["--delete", "--max-batches", "2", "--batch-limit", "2"], c, CONFIRMED)
        self.assertIn("deleted=1", out2)
        self.assertIn("stop=complete", out2)
        self.assertEqual(set(c.store), {"f"})

    def test_stalled_batch_stops_with_no_progress_and_deletes_nothing_ineligible(self):
        c = Client()
        c.store = {
            "u1": doc(NOW - timedelta(days=3), approved=False),
            "u2": doc(NOW - timedelta(days=2), approved=False),
            "e": doc(NOW - timedelta(days=1)),
        }
        code, out, calls = run_cli(["--delete", "--max-batches", "5", "--batch-limit", "2"], c, CONFIRMED)
        self.assertEqual(code, 0)
        self.assertIn("stop=no_progress", out)
        self.assertIn("deleted=0", out)
        self.assertEqual(len(calls), 2)  # stalled case batch + unified related-record pass
        self.assertEqual(set(c.store), {"u1", "u2", "e"})

    def test_project_mismatch_deletes_nothing_and_leaks_nothing(self):
        c = fresh()
        c.project = "prod-project-SECRET"
        code, out, _ = run_cli(["--delete"], c, CONFIRMED)
        self.assertEqual(code, 1)
        self.assertIn("deleted_so_far=0", out)
        self.assertEqual(c.collection_calls, 0)
        self.assertEqual(len(c.store), 2)
        for private in ("prod-project-SECRET", "dev-project-test"):
            self.assertNotIn(private, out)

    def test_output_has_counts_only(self):
        _, out, _ = run_cli([], fresh())
        for private in (UID, TEXT, "expired", "future"):
            self.assertNotIn(private, out)

    def test_bad_batch_limit_is_reported_safely(self):
        code, out, _ = run_cli(["--batch-limit", "0"], fresh())
        self.assertEqual(code, 1)
        self.assertIn("deleted_so_far=0", out)

    def test_bad_max_batches_is_rejected_before_any_client_use(self):
        for value in ("0", "21", "-1"):
            with self.subTest(value=value):
                c = fresh()
                code, out, calls = run_cli(["--delete", "--max-batches", value], c, CONFIRMED)
                self.assertEqual(code, 1)
                self.assertEqual(calls, [])
                self.assertEqual(len(c.store), 2)


if __name__ == "__main__":
    unittest.main()
