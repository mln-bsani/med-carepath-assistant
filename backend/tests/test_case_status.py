"""Unit tests for the pure case-status foundation (standard library only)."""

import itertools
import sys
import unittest
from pathlib import Path

# Make `app` importable when this file is run from any working directory.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.cases.status import (  # noqa: E402
    ALLOWED_TRANSITIONS,
    CaseStatus,
    allowed_next_statuses,
    is_terminal_status,
    is_transition_allowed,
    parse_status,
)

# Written out independently of the module so the tests are not circular.
EXPECTED_STATUS_VALUES = {
    "submitted",
    "under_review",
    "awaiting_patient_info",
    "referral_provided",
    "closed",
    "closed_no_review",
}

EXPECTED_ALLOWED = {
    ("submitted", "under_review"),
    ("submitted", "closed_no_review"),
    ("under_review", "awaiting_patient_info"),
    ("under_review", "referral_provided"),
    ("under_review", "closed"),
    ("awaiting_patient_info", "under_review"),
    ("awaiting_patient_info", "closed"),
    ("referral_provided", "closed"),
}

TERMINAL_VALUES = {"closed", "closed_no_review"}

ALL_VALUES = sorted(EXPECTED_STATUS_VALUES)
ALL_PAIRS = list(itertools.product(ALL_VALUES, ALL_VALUES))
PROHIBITED = [pair for pair in ALL_PAIRS if pair not in EXPECTED_ALLOWED]


class StatusDefinitionTests(unittest.TestCase):
    def test_exact_status_values(self):
        self.assertEqual({s.value for s in CaseStatus}, EXPECTED_STATUS_VALUES)
        self.assertEqual(len(CaseStatus), 6)

    def test_pair_counts_are_as_expected(self):
        self.assertEqual(len(ALL_PAIRS), 36)
        self.assertEqual(len(EXPECTED_ALLOWED), 8)
        self.assertEqual(len(PROHIBITED), 28)

    def test_table_has_entry_for_every_status(self):
        self.assertEqual(set(ALLOWED_TRANSITIONS.keys()), set(CaseStatus))

    def test_table_matches_expected_exactly(self):
        actual = {
            (src.value, dst.value)
            for src, targets in ALLOWED_TRANSITIONS.items()
            for dst in targets
        }
        self.assertEqual(actual, EXPECTED_ALLOWED)

    def test_table_is_read_only(self):
        with self.assertRaises(TypeError):
            ALLOWED_TRANSITIONS[CaseStatus.CLOSED] = frozenset(  # type: ignore[index]
                {CaseStatus.SUBMITTED}
            )
        for targets in ALLOWED_TRANSITIONS.values():
            self.assertIsInstance(targets, frozenset)


class PermittedTransitionTests(unittest.TestCase):
    def test_every_permitted_transition_with_enum_members(self):
        for src, dst in sorted(EXPECTED_ALLOWED):
            with self.subTest(src=src, dst=dst):
                self.assertTrue(
                    is_transition_allowed(CaseStatus(src), CaseStatus(dst))
                )

    def test_every_permitted_transition_with_strings(self):
        for src, dst in sorted(EXPECTED_ALLOWED):
            with self.subTest(src=src, dst=dst):
                self.assertTrue(is_transition_allowed(src, dst))

    def test_mixed_enum_and_string_inputs(self):
        self.assertTrue(is_transition_allowed(CaseStatus.SUBMITTED, "under_review"))
        self.assertTrue(is_transition_allowed("under_review", CaseStatus.CLOSED))


class ProhibitedTransitionTests(unittest.TestCase):
    def test_every_prohibited_transition_with_strings(self):
        for src, dst in PROHIBITED:
            with self.subTest(src=src, dst=dst):
                self.assertFalse(is_transition_allowed(src, dst))

    def test_every_prohibited_transition_with_enum_members(self):
        for src, dst in PROHIBITED:
            with self.subTest(src=src, dst=dst):
                self.assertFalse(
                    is_transition_allowed(CaseStatus(src), CaseStatus(dst))
                )

    def test_self_transitions_are_prohibited(self):
        for value in ALL_VALUES:
            with self.subTest(status=value):
                self.assertFalse(is_transition_allowed(value, value))

    def test_notable_prohibited_examples(self):
        # Cannot skip review straight to closed or referral.
        self.assertFalse(is_transition_allowed("submitted", "closed"))
        self.assertFalse(is_transition_allowed("submitted", "referral_provided"))
        self.assertFalse(is_transition_allowed("submitted", "awaiting_patient_info"))
        # Cannot go backwards to submitted.
        self.assertFalse(is_transition_allowed("under_review", "submitted"))
        # Referral can only be closed, not reopened or re-queried.
        self.assertFalse(is_transition_allowed("referral_provided", "under_review"))
        self.assertFalse(
            is_transition_allowed("referral_provided", "awaiting_patient_info")
        )
        # A no-review closure cannot become a review.
        self.assertFalse(is_transition_allowed("closed_no_review", "under_review"))


class TerminalStatusTests(unittest.TestCase):
    def test_terminal_statuses_have_no_next_status(self):
        for value in sorted(TERMINAL_VALUES):
            with self.subTest(status=value):
                self.assertEqual(allowed_next_statuses(value), frozenset())
                self.assertTrue(is_terminal_status(value))

    def test_nothing_can_follow_a_terminal_status(self):
        for src in sorted(TERMINAL_VALUES):
            for dst in ALL_VALUES:
                with self.subTest(src=src, dst=dst):
                    self.assertFalse(is_transition_allowed(src, dst))

    def test_non_terminal_statuses(self):
        for value in sorted(EXPECTED_STATUS_VALUES - TERMINAL_VALUES):
            with self.subTest(status=value):
                self.assertFalse(is_terminal_status(value))
                self.assertGreater(len(allowed_next_statuses(value)), 0)

    def test_allowed_next_statuses_matches_expected(self):
        for src in ALL_VALUES:
            expected = {CaseStatus(d) for s, d in EXPECTED_ALLOWED if s == src}
            with self.subTest(status=src):
                self.assertEqual(allowed_next_statuses(src), frozenset(expected))


class InvalidInputTests(unittest.TestCase):
    UNKNOWN_STRINGS = [
        "unknown",
        "",
        " ",
        "Submitted",
        "SUBMITTED",
        " submitted",
        "submitted ",
        "under review",
        "under-review",
        "open",
    ]
    WRONG_TYPES = [None, 1, 0, True, False, 1.5, b"submitted", ["submitted"], object()]

    def test_parse_status_accepts_members_and_exact_strings(self):
        for status in CaseStatus:
            with self.subTest(status=status.value):
                self.assertIs(parse_status(status), status)
                self.assertIs(parse_status(status.value), status)

    def test_unknown_strings_raise_value_error(self):
        for bad in self.UNKNOWN_STRINGS:
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    parse_status(bad)

    def test_wrong_types_raise_type_error(self):
        for bad in self.WRONG_TYPES:
            with self.subTest(value=repr(bad)):
                with self.assertRaises(TypeError):
                    parse_status(bad)

    def test_invalid_current_status_is_rejected(self):
        with self.assertRaises(ValueError):
            is_transition_allowed("unknown", "under_review")
        with self.assertRaises(TypeError):
            is_transition_allowed(None, "under_review")

    def test_invalid_target_status_is_rejected(self):
        with self.assertRaises(ValueError):
            is_transition_allowed("submitted", "unknown")
        with self.assertRaises(TypeError):
            is_transition_allowed("submitted", 5)

    def test_invalid_input_never_returns_true(self):
        for bad in self.UNKNOWN_STRINGS + self.WRONG_TYPES:
            with self.subTest(value=repr(bad)):
                with self.assertRaises((TypeError, ValueError)):
                    is_transition_allowed("submitted", bad)
                with self.assertRaises((TypeError, ValueError)):
                    is_transition_allowed(bad, "under_review")

    def test_helpers_reject_invalid_input(self):
        with self.assertRaises(ValueError):
            allowed_next_statuses("unknown")
        with self.assertRaises(ValueError):
            is_terminal_status("unknown")
        with self.assertRaises(TypeError):
            allowed_next_statuses(None)
        with self.assertRaises(TypeError):
            is_terminal_status(None)

    def test_error_messages_do_not_echo_input(self):
        marker = "PRIVATE-MARKER-12345"
        with self.assertRaises(ValueError) as ctx:
            parse_status(marker)
        self.assertNotIn(marker, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
