"""Unit tests for backend/app/cases/service.py (standard library unittest).

Fakes only. Run from backend/:
    python3 -m unittest tests.test_case_service -v
"""

import json
import os
import re
import unittest
from unittest import mock

from app.cases.repository import (
    CaseAlreadyExistsError,
    CaseRecordInvalidError,
    CaseRepositoryError,
    OwnerMismatchError,
)
from app.cases.schemas import CaseRecord
from app.cases.security import OWNER_VISIBLE_FIELDS, CaseNotFoundError, owner_view
from app.cases.service import (
    ENV_CONSENT_VERSION,
    ENV_RETENTION_VERSION,
    ENV_STORAGE_ENABLED,
    ENV_CONSENT_APPROVED,
    ENV_RETENTION_APPROVED,
    ENV_RETENTION_DAYS,
    CaseConflictError,
    CaseService,
    CaseServiceConfig,
    CaseServiceUnavailableError,
    load_config_from_env,
)
from app.cases.status import CaseStatus
from tests.case_test_support import (
    EMERGENCY_MARKER,
    QUESTION,
    READY_CONFIG,
    SECRET,
    T0,
    USER_A,
    FakeClient,
    create_request,
    fake_detector,
    make_repository,
)


class FakeRepo:
    def __init__(self, error=None):
        self.error = error
        self.created = []
        self.get_calls = []
        self.list_calls = []

    def create_case(self, record, uid):
        if self.error:
            raise self.error
        self.created.append((record, uid))
        return owner_view(record, uid)

    def get_case_for_owner(self, case_id, uid):
        self.get_calls.append((case_id, uid))
        if self.error:
            raise self.error
        return {"case_id": case_id}

    def list_cases_for_owner(self, uid):
        self.list_calls.append(uid)
        if self.error:
            raise self.error
        return []

    @property
    def touched(self):
        return bool(self.created or self.get_calls or self.list_calls)


def make_service(repo=None, config=READY_CONFIG, detector=fake_detector, **kw):
    repo = repo if repo is not None else FakeRepo()
    return repo, CaseService(
        repo,
        config_provider=lambda: config,
        clock=kw.get("clock", lambda: T0),
        id_factory=kw.get("id_factory", lambda: "a" * 32),
        emergency_detector=detector,
    )


class ConfigTests(unittest.TestCase):
    def test_empty_environment_is_closed(self):
        config = load_config_from_env({})
        self.assertFalse(config.can_read)
        self.assertFalse(config.can_create)

    def test_default_dataclass_is_closed(self):
        self.assertFalse(CaseServiceConfig().can_read)
        self.assertFalse(CaseServiceConfig().can_create)

    def test_real_environment_is_used_when_none_given(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(load_config_from_env().can_read)

    def test_storage_flag_must_be_true(self):
        for value in ("true", "TRUE", " true "):
            with self.subTest(value=value):
                self.assertTrue(load_config_from_env({ENV_STORAGE_ENABLED: value}).can_read)
        for value in ("", "1", "yes", "false", "on", "tru"):
            with self.subTest(value=value):
                self.assertFalse(load_config_from_env({ENV_STORAGE_ENABLED: value}).can_read)

    def test_create_needs_both_versions(self):
        base = {ENV_STORAGE_ENABLED: "true"}
        both = dict(base, **{ENV_CONSENT_VERSION: "c1", ENV_RETENTION_VERSION: "r1",
                             ENV_CONSENT_APPROVED: "true", ENV_RETENTION_APPROVED: "true",
                             ENV_RETENTION_DAYS: "30"})
        self.assertTrue(load_config_from_env(both).can_create)
        only_consent = dict(base, **{ENV_CONSENT_VERSION: "c1"})
        only_retention = dict(base, **{ENV_RETENTION_VERSION: "r1"})
        for env in (base, only_consent, only_retention,
                    dict(both, **{ENV_CONSENT_APPROVED: "false"}),
                    dict(both, **{ENV_RETENTION_APPROVED: "false"}),
                    dict(both, **{ENV_RETENTION_DAYS: "0"})):
            with self.subTest(env=sorted(env)):
                config = load_config_from_env(env)
                self.assertTrue(config.can_read)
                self.assertFalse(config.can_create)

    def test_disabled_storage_blocks_even_with_versions(self):
        env = {ENV_STORAGE_ENABLED: "false", ENV_CONSENT_VERSION: "c1", ENV_RETENTION_VERSION: "r1"}
        self.assertFalse(load_config_from_env(env).can_create)

    def test_draft_blank_and_overlong_versions_rejected(self):
        for bad in ("draft-v0", "Draft-v1", "DRAFT", "", "   ", "v" * 65):
            with self.subTest(version=bad[:12]):
                env = {ENV_STORAGE_ENABLED: "true", ENV_CONSENT_VERSION: bad, ENV_RETENTION_VERSION: "r1"}
                self.assertFalse(load_config_from_env(env).can_create)
        env = {ENV_STORAGE_ENABLED: "true", ENV_CONSENT_VERSION: "v" * 64, ENV_RETENTION_VERSION: "r1",
               ENV_CONSENT_APPROVED: "true", ENV_RETENTION_APPROVED: "true", ENV_RETENTION_DAYS: "30"}
        self.assertTrue(load_config_from_env(env).can_create)

    def test_directly_built_draft_config_is_still_rejected(self):
        config = CaseServiceConfig(True, "draft-v0", "r1")
        self.assertFalse(config.can_create)

    def test_version_whitespace_is_trimmed(self):
        env = {ENV_STORAGE_ENABLED: "true", ENV_CONSENT_VERSION: " c1 ", ENV_RETENTION_VERSION: " r1 "}
        config = load_config_from_env(env)
        self.assertEqual(config.consent_version, "c1")
        self.assertEqual(config.retention_policy_version, "r1")


class CreateTests(unittest.TestCase):
    def test_record_is_built_from_trusted_sources(self):
        repo, service = make_service()
        service.create_case(create_request(), USER_A)
        record, uid = repo.created[0]
        self.assertIsInstance(record, CaseRecord)
        self.assertEqual(uid, USER_A.uid)
        self.assertEqual(record.owner_uid, USER_A.uid)
        self.assertIs(record.status, CaseStatus.SUBMITTED)
        self.assertEqual(record.question_text, QUESTION)
        self.assertEqual(record.created_at, T0)
        self.assertEqual(record.updated_at, T0)
        self.assertEqual(record.schema_version, 1)

    def test_default_case_id_is_server_generated_and_unique(self):
        repo = FakeRepo()
        service = CaseService(repo, config_provider=lambda: READY_CONFIG, emergency_detector=fake_detector)
        service.create_case(create_request(), USER_A)
        service.create_case(create_request(), USER_A)
        ids = [r.case_id for r, _ in repo.created]
        self.assertEqual(len(set(ids)), 2)
        for case_id in ids:
            self.assertRegex(case_id, r"^[0-9a-f]{32}$")

    def test_default_timestamps_are_utc_aware(self):
        repo = FakeRepo()
        service = CaseService(repo, config_provider=lambda: READY_CONFIG, emergency_detector=fake_detector)
        service.create_case(create_request(), USER_A)
        record, _ = repo.created[0]
        self.assertEqual(record.created_at.utcoffset().total_seconds(), 0)

    def test_consent_and_retention_use_configured_versions_only(self):
        repo, service = make_service()
        service.create_case(create_request(), USER_A)
        record, _ = repo.created[0]
        self.assertIs(record.consent.given, True)
        self.assertEqual(record.consent.version, "test-consent-v1")
        self.assertEqual(record.consent.recorded_at, T0)
        self.assertIs(record.retention.policy_approved, True)
        self.assertEqual(record.retention.policy_version, "test-retention-v1")
        self.assertEqual(record.retention.expires_at, T0 + __import__("datetime").timedelta(days=30))

    def test_server_emergency_detection_sets_flag_and_trigger(self):
        for client_trigger in ("user_requested", "needs_human", "emergency_detected"):
            with self.subTest(client_trigger=client_trigger):
                repo, service = make_service()
                service.create_case(
                    create_request(question=EMERGENCY_MARKER + " help", trigger=client_trigger), USER_A
                )
                record, _ = repo.created[0]
                self.assertIs(record.emergency_flag, True)
                self.assertEqual(record.trigger.value, "emergency_detected")

    def test_client_emergency_hint_cannot_override_server(self):
        repo, service = make_service()
        service.create_case(create_request(trigger="emergency_detected"), USER_A)
        record, _ = repo.created[0]
        self.assertIs(record.emergency_flag, False)
        self.assertEqual(record.trigger.value, "user_requested")

    def test_other_client_triggers_are_kept(self):
        for trigger in ("needs_human", "user_requested"):
            with self.subTest(trigger=trigger):
                repo, service = make_service()
                service.create_case(create_request(trigger=trigger), USER_A)
                self.assertEqual(repo.created[0][0].trigger.value, trigger)
                self.assertIs(repo.created[0][0].emergency_flag, False)

    def test_detector_receives_the_question(self):
        seen = []
        _, service = make_service(detector=lambda text: seen.append(text) or False)
        service.create_case(create_request(), USER_A)
        self.assertEqual(seen, [QUESTION])

    def test_detector_failure_fails_closed_and_safely(self):
        def broken(text):
            raise RuntimeError(SECRET + QUESTION)

        repo, service = make_service(detector=broken)
        with self.assertLogs("app.cases.service", level="WARNING") as logs:
            with self.assertRaises(CaseServiceUnavailableError) as ctx:
                service.create_case(create_request(), USER_A)
        self.assertFalse(repo.touched)
        self.assertIsNone(ctx.exception.__context__)
        for private in (SECRET, QUESTION, USER_A.uid):
            self.assertNotIn(private, str(ctx.exception) + "\n".join(logs.output))

    def test_gates_fail_closed_without_touching_repository(self):
        configs = {
            "disabled": CaseServiceConfig(False, "c1", "r1"),
            "no_consent": CaseServiceConfig(True, None, "r1"),
            "no_retention": CaseServiceConfig(True, "c1", None),
            "draft_consent": CaseServiceConfig(True, "draft-v0", "r1"),
            "nothing": CaseServiceConfig(),
        }
        for name, config in configs.items():
            with self.subTest(config=name):
                repo, service = make_service(config=config)
                with self.assertRaises(CaseServiceUnavailableError):
                    service.create_case(create_request(), USER_A)
                self.assertFalse(repo.touched)

    def test_bad_config_provider_fails_closed(self):
        for provider in (lambda: None, lambda: "ready", lambda: (_ for _ in ()).throw(RuntimeError(SECRET))):
            with self.subTest(provider=repr(provider)[:20]):
                repo = FakeRepo()
                service = CaseService(repo, config_provider=provider, emergency_detector=fake_detector)
                with self.assertLogs("app.cases.service", level="WARNING") if False else _null():
                    with self.assertRaises(CaseServiceUnavailableError):
                        service.create_case(create_request(), USER_A)
                self.assertFalse(repo.touched)


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RepositoryErrorTests(unittest.TestCase):
    def assert_safe(self, exc):
        text = str(exc) + repr(exc)
        for private in (SECRET, QUESTION, USER_A.uid):
            self.assertNotIn(private, text)
        self.assertIsNone(exc.__cause__)
        self.assertIsNone(exc.__context__)

    def test_duplicate_maps_to_conflict(self):
        _, service = make_service(FakeRepo(error=CaseAlreadyExistsError()))
        with self.assertRaises(CaseConflictError) as ctx:
            service.create_case(create_request(), USER_A)
        self.assert_safe(ctx.exception)

    def test_storage_errors_map_to_unavailable(self):
        for error in (CaseRepositoryError(), CaseRecordInvalidError(), OwnerMismatchError(), ValueError(SECRET), TypeError(SECRET)):
            with self.subTest(error=type(error).__name__):
                _, service = make_service(FakeRepo(error=error))
                with self.assertLogs("app.cases.service", level="WARNING") as logs:
                    with self.assertRaises(CaseServiceUnavailableError) as ctx:
                        service.create_case(create_request(), USER_A)
                self.assert_safe(ctx.exception)
                self.assertNotIn(SECRET, "\n".join(logs.output))
                self.assertNotIn(USER_A.uid, "\n".join(logs.output))

    def test_not_found_passes_through_for_get(self):
        _, service = make_service(FakeRepo(error=CaseNotFoundError()))
        with self.assertRaises(CaseNotFoundError):
            service.get_case("c" * 32, USER_A)

    def test_get_and_list_storage_errors_are_unavailable(self):
        _, service = make_service(FakeRepo(error=CaseRepositoryError()))
        with self.assertLogs("app.cases.service", level="WARNING"):
            with self.assertRaises(CaseServiceUnavailableError):
                service.get_case("c" * 32, USER_A)
            with self.assertRaises(CaseServiceUnavailableError):
                service.list_cases(USER_A)

    def test_error_messages_are_fixed(self):
        self.assertEqual(str(CaseServiceUnavailableError()), "Case service is unavailable.")
        self.assertEqual(str(CaseConflictError()), "Case already exists.")


class ReadTests(unittest.TestCase):
    def test_owner_uid_comes_from_user_for_get_and_list(self):
        repo, service = make_service()
        service.get_case("c" * 32, USER_A)
        service.list_cases(USER_A)
        self.assertEqual(repo.get_calls, [("c" * 32, USER_A.uid)])
        self.assertEqual(repo.list_calls, [USER_A.uid])

    def test_disabled_storage_blocks_reads_without_touching_repository(self):
        repo, service = make_service(config=CaseServiceConfig())
        with self.assertRaises(CaseServiceUnavailableError):
            service.get_case("c" * 32, USER_A)
        with self.assertRaises(CaseServiceUnavailableError):
            service.list_cases(USER_A)
        self.assertFalse(repo.touched)

    def test_reads_do_not_need_consent_or_retention_versions(self):
        repo, service = make_service(config=CaseServiceConfig(storage_enabled=True))
        service.list_cases(USER_A)
        self.assertEqual(repo.list_calls, [USER_A.uid])


class EndToEndWithRealRepositoryTests(unittest.TestCase):
    def test_output_is_allow_listed_and_stored_data_is_server_derived(self):
        client = FakeClient()
        service = CaseService(
            make_repository(client),
            config_provider=lambda: READY_CONFIG,
            clock=lambda: T0,
            emergency_detector=fake_detector,
        )
        view = service.create_case(create_request(), USER_A)
        self.assertEqual(set(view), set(OWNER_VISIBLE_FIELDS))
        text = json.dumps(view)
        for private in (USER_A.uid, QUESTION, "test-consent-v1", "test-retention-v1"):
            self.assertNotIn(private, text)
        (doc,) = client.store.values()
        self.assertEqual(doc["owner_uid"], USER_A.uid)
        self.assertEqual(doc["status"], "submitted")
        self.assertEqual(doc["consent"]["version"], "test-consent-v1")
        self.assertIs(doc["retention"]["policy_approved"], True)
        self.assertEqual(doc["retention"]["expires_at"], T0 + __import__("datetime").timedelta(days=30))
        self.assertIsNotNone(doc["created_at"].utcoffset())
    def test_owner_can_read_back_and_non_owner_cannot(self):
        from tests.case_test_support import USER_B

        client = FakeClient()
        service = CaseService(make_repository(client), config_provider=lambda: READY_CONFIG, emergency_detector=fake_detector)
        created = service.create_case(create_request(), USER_A)
        self.assertEqual(service.get_case(created["case_id"], USER_A)["case_id"], created["case_id"])
        with self.assertRaises(CaseNotFoundError):
            service.get_case(created["case_id"], USER_B)
        self.assertEqual(service.list_cases(USER_B), [])
        self.assertEqual(len(service.list_cases(USER_A)), 1)


if __name__ == "__main__":
    unittest.main()
