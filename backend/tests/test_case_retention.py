"""Tests for app.cases.retention. Run from backend/:
    python3 -m unittest tests.test_case_retention -v
"""
import unittest
from datetime import datetime, timedelta, timezone

from app.cases.retention import (
    MAX_RETENTION_DAYS, MIN_RETENTION_DAYS, compute_expiry, is_expired,
)

UTC = timezone.utc
T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class ComputeExpiryTests(unittest.TestCase):
    def test_adds_days_in_utc(self):
        self.assertEqual(compute_expiry(T0, 30), T0 + timedelta(days=30))
        self.assertEqual(compute_expiry(T0, 30).utcoffset(), timedelta(0))

    def test_other_timezone_is_normalised(self):
        local = datetime(2026, 1, 1, 13, 0, tzinfo=timezone(timedelta(hours=1)))
        self.assertEqual(compute_expiry(local, 1), T0 + timedelta(days=1))

    def test_bounds(self):
        compute_expiry(T0, MIN_RETENTION_DAYS)
        compute_expiry(T0, MAX_RETENTION_DAYS)
        for bad in (0, -1, MAX_RETENTION_DAYS + 1, True, False, 1.5, "30", None):
            with self.subTest(days=repr(bad)):
                with self.assertRaises(ValueError):
                    compute_expiry(T0, bad)

    def test_naive_or_wrong_type_created_at_rejected(self):
        for bad in (datetime(2026, 1, 1), None, "2026-01-01", 5):
            with self.subTest(created=repr(bad)):
                with self.assertRaises(ValueError):
                    compute_expiry(bad, 30)


class IsExpiredTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertTrue(is_expired(T0, T0))
        self.assertTrue(is_expired(T0, T0 + timedelta(microseconds=1)))
        self.assertFalse(is_expired(T0, T0 - timedelta(microseconds=1)))

    def test_missing_or_invalid_expiry_is_never_expired(self):
        for bad in (None, "2020-01-01", 0, datetime(2020, 1, 1), [], {}):
            with self.subTest(expiry=repr(bad)):
                self.assertFalse(is_expired(bad, T0))

    def test_now_must_be_aware(self):
        for bad in (datetime(2026, 1, 1), None, "now"):
            with self.subTest(now=repr(bad)):
                with self.assertRaises(ValueError):
                    is_expired(T0, bad)

    def test_datetime_subclass_accepted(self):
        class Fs(datetime):
            pass

        self.assertTrue(is_expired(Fs(2020, 1, 1, tzinfo=UTC), T0))


if __name__ == "__main__":
    unittest.main()
