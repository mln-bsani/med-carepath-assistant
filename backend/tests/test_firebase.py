"""Tests for app.core.firebase (fakes only: no Firebase, no Google APIs, no network).

Run from backend/:
    python3 -m unittest tests.test_firebase -v
"""
import ast
import inspect
import json
import os
import types
import unittest
from unittest import mock

import app.core.firebase as fb
from app.core.project_guard import ProjectIsolationError, verify_development_project

DEV = "m-cpa-development"
PROD = "med-carepath-assistant"
DEV_SA = "mcpa-development-backend@m-cpa-development.iam.gserviceaccount.com"
SECRET = "SECRET-KEY-MATERIAL-123"
LOGGER = "app.core.firebase"
HAUSA = "FIREBASE_SERVICE_ACCOUNT_JSON ba ya cikin .env fayil!"
GENERIC = "Firebase configuration is invalid."
SEL = fb.ENV_SELECTOR
JSON_ENV = fb.SERVICE_ACCOUNT_ENV


def prod_json(**overrides):
    data = {"type": "service_account", "project_id": PROD,
            "private_key": SECRET, "client_email": "svc@example.invalid"}
    data.update(overrides)
    return json.dumps(data)


class FakeApp:
    def __init__(self, project_id, credential=None):
        self.project_id = project_id
        self.credential = credential


class FakeAdmin:
    def __init__(self):
        self.apps = {}
        self.get_calls = []
        self.init_calls = []
        self.init_error = None
        self.race = False

    def get_app(self, name="[DEFAULT]"):
        self.get_calls.append(name)
        if name not in self.apps:
            raise ValueError("app does not exist")
        return self.apps[name]

    def initialize_app(self, credential=None, options=None, name="[DEFAULT]"):
        self.init_calls.append((credential, dict(options or {}), name))
        if self.init_error is not None:
            raise self.init_error
        app = FakeApp((options or {}).get("projectId"), credential)
        if self.race:
            self.apps[name] = app
            raise ValueError("app already exists")
        if name in self.apps:
            raise ValueError("app already exists")
        self.apps[name] = app
        return app


class FakeFirestore:
    def __init__(self):
        self.calls = []
        self.error = None
        self.override = None
        self.use_override = False

    def client(self, app=None, database_id=None):
        self.calls.append(app)
        if self.error is not None:
            raise self.error
        project = self.override if self.use_override else getattr(app, "project_id", None)
        return types.SimpleNamespace(project=project)


class Base(unittest.TestCase):
    def setUp(self):
        previous_owned_apps = dict(fb._OWNED_APPS)
        fb._OWNED_APPS.clear()

        def restore_owned_apps():
            fb._OWNED_APPS.clear()
            fb._OWNED_APPS.update(previous_owned_apps)

        self.addCleanup(restore_owned_apps)

        self.admin = FakeAdmin()
        self.creds = mock.Mock()
        self.creds.Certificate.return_value = mock.sentinel.certificate
        self.fs = FakeFirestore()
        self.adc = mock.Mock(return_value=(mock.sentinel.adc_credentials, DEV_SA))
        for patcher in (
            mock.patch.object(fb, "firebase_admin", self.admin),
            mock.patch.object(fb, "credentials", self.creds),
            mock.patch.object(fb, "firestore", self.fs),
            mock.patch.object(fb, "_load_adc", self.adc),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.set_env()

    def set_env(self, **env):
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_fixed_error(self, exc, message=GENERIC):
        self.assertEqual(str(exc), message)
        self.assertIsNone(exc.__cause__)
        self.assertIsNone(exc.__context__)

    def assert_nothing_initialised(self):
        self.assertEqual(self.admin.init_calls, [])
        self.assertEqual(self.fs.calls, [])
        self.creds.Certificate.assert_not_called()


class SelectorTests(Base):
    def test_missing_or_invalid_selector_fails_closed(self):
        for value in (None, "", " ", "Development", "PRODUCTION", " development",
                      "production ", "dev", "prod", "staging", "both", "development,production"):
            with self.subTest(value=repr(value)):
                self.set_env(**({} if value is None else {SEL: value}))
                for call in (fb.get_firebase_app, fb.get_firestore_client):
                    with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                        call()
                    self.assert_fixed_error(ctx.exception)
        self.assert_nothing_initialised()
        self.assertEqual(self.admin.get_calls, [])
        self.adc.assert_not_called()

    def test_selector_is_read_at_call_time(self):
        self.set_env(**{SEL: "development"})
        dev_app = fb.get_firebase_app()
        self.set_env(**{SEL: "production", JSON_ENV: prod_json()})
        prod_app = fb.get_firebase_app()
        self.assertEqual((dev_app.project_id, prod_app.project_id), (DEV, PROD))
        self.assertIsNot(dev_app, prod_app)

    def test_error_is_a_value_error_for_existing_callers(self):
        self.assertTrue(issubclass(fb.FirebaseConfigurationError, ValueError))

class DevelopmentTests(Base):
    def test_development_uses_verified_adc_with_named_app_and_project(self):
        self.set_env(**{SEL: "development"})
        app = fb.get_firebase_app()
        (credential, options, name), = self.admin.init_calls
        self.assertEqual((name, options), ("mcpa-development", {"projectId": DEV}))
        self.assertIs(credential.get_credential(), mock.sentinel.adc_credentials)
        self.assertEqual(app.project_id, DEV)
        self.creds.Certificate.assert_not_called()

    def test_development_never_reads_production_json(self):
        self.set_env(**{SEL: "development", JSON_ENV: prod_json()})
        reads = []

        def recorder(key, default=None):
            reads.append(key)
            return os.environ.get(key, default)

        with mock.patch.object(fb.os, "getenv", side_effect=recorder):
            fb.get_firebase_app()
        self.assertNotIn(JSON_ENV, reads)
        self.creds.Certificate.assert_not_called()

    def test_only_the_expected_impersonation_target_is_accepted(self):
        bad = (None, "", "someone@example.com", " " + DEV_SA, DEV_SA.upper(),
               "mcpa-production@med-carepath-assistant.iam.gserviceaccount.com",
               "other@m-cpa-development.iam.gserviceaccount.com", 5, ["x"])
        for principal in bad:
            with self.subTest(principal=repr(principal)):
                self.adc.return_value = (mock.sentinel.adc_credentials, principal)
                self.set_env(**{SEL: "development", JSON_ENV: prod_json()})
                with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                    fb.get_firebase_app()
                self.assert_fixed_error(ctx.exception)
        self.assertEqual(self.admin.init_calls, [])
        self.creds.Certificate.assert_not_called()

    def test_adc_load_failure_is_fixed_and_does_not_leak(self):
        self.adc.side_effect = RuntimeError(SECRET)
        self.set_env(**{SEL: "development"})
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                fb.get_firestore_client()
        self.assert_fixed_error(ctx.exception)
        self.assertNotIn(SECRET, str(ctx.exception) + repr(ctx.exception) + "\n".join(logs.output))
        self.assertIn("RuntimeError", "\n".join(logs.output))
        self.assertEqual(self.admin.init_calls, [])


class LoadAdcTests(unittest.TestCase):
    SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]

    def run_load(self, creds, impersonated_class):
        from google.auth import impersonated_credentials

        with mock.patch("google.auth.default", return_value=(creds, "p")) as default, \
                mock.patch.object(impersonated_credentials, "Credentials", impersonated_class):
            result = fb._load_adc()
        default.assert_called_once_with(scopes=self.SCOPES)
        return result

    def test_impersonated_credentials_report_their_target(self):
        class Imp:
            service_account_email = DEV_SA

        creds = Imp()
        self.assertEqual(self.run_load(creds, Imp), (creds, DEV_SA))

    def test_signer_email_is_a_fallback(self):
        class Imp:
            signer_email = DEV_SA

        self.assertEqual(self.run_load(Imp(), Imp)[1], DEV_SA)

    def test_non_impersonated_credentials_have_no_principal(self):
        class Imp:
            service_account_email = DEV_SA

        class UserCreds:
            service_account_email = DEV_SA  # must NOT be trusted

        self.assertIsNone(self.run_load(UserCreds(), Imp)[1])

    def test_non_string_principal_is_rejected(self):
        class Imp:
            service_account_email = 5

        self.assertIsNone(self.run_load(Imp(), Imp)[1])


class ProductionTests(Base):
    def test_production_requires_the_json(self):
        self.set_env(**{SEL: "production"})
        with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
            fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception, HAUSA)
        self.assert_nothing_initialised()
        self.adc.assert_not_called()

    def test_invalid_or_unusable_json_fails_closed_without_leaking(self):
        cases = {
            "broken": '{"private_key": "%s", broken' % SECRET,
            "list": json.dumps([SECRET]),
            "string": json.dumps(SECRET),
            "no_project_id": json.dumps({"private_key": SECRET}),
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                self.set_env(**{SEL: "production", JSON_ENV: raw})
                with self.assertLogs(LOGGER, level="WARNING") if name == "broken" else self.assertNoLogs(LOGGER, level="WARNING") as logs:
                    with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                        fb.get_firebase_app()
                self.assert_fixed_error(ctx.exception)
                self.assertNotIn(SECRET, str(ctx.exception) + repr(ctx.exception))
                if name == "broken":
                    self.assertNotIn(SECRET, "\n".join(logs.output))
        self.assertEqual(self.admin.init_calls, [])
        self.creds.Certificate.assert_not_called()
        self.adc.assert_not_called()

    def test_mismatched_project_ids_are_rejected(self):
        for project in (DEV, "other-project", "", None, 5, PROD.upper(), PROD + "-x"):
            with self.subTest(project=repr(project)):
                self.set_env(**{SEL: "production", JSON_ENV: prod_json(project_id=project)})
                with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                    fb.get_firebase_app()
                self.assert_fixed_error(ctx.exception)
        self.creds.Certificate.assert_not_called()
        self.assertEqual(self.admin.init_calls, [])

    def test_only_the_expected_production_project_is_accepted(self):
        self.set_env(**{SEL: "production", JSON_ENV: prod_json()})
        app = fb.get_firebase_app()
        (credential, options, name), = self.admin.init_calls
        self.assertEqual((name, options), ("mcpa-production", {"projectId": PROD}))
        self.assertIs(credential, mock.sentinel.certificate)
        self.assertEqual(json.loads(prod_json()), self.creds.Certificate.call_args.args[0])
        self.assertEqual(app.project_id, PROD)
        self.adc.assert_not_called()

    def test_certificate_failure_does_not_leak(self):
        self.creds.Certificate.side_effect = RuntimeError(SECRET)
        self.set_env(**{SEL: "production", JSON_ENV: prod_json()})
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception)
        self.assertNotIn(SECRET, "\n".join(logs.output) + repr(ctx.exception))


class NamedAppTests(Base):
    def test_preexisting_same_project_app_is_rejected_without_identity_proof(self):
        # A matching project ID does not establish which credentials created it.
        self.admin.apps["mcpa-development"] = FakeApp(DEV, mock.sentinel.unknown_credential)
        self.set_env(**{SEL: "development"})
        with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
            fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception)
        self.assertEqual(self.admin.init_calls, [])

    def test_preexisting_production_app_is_rejected_without_identity_proof(self):
        self.admin.apps["mcpa-production"] = FakeApp(PROD, mock.sentinel.unknown_credential)
        self.set_env(**{SEL: "production", JSON_ENV: prod_json()})
        with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
            fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception)
        self.assertEqual(self.admin.init_calls, [])
        self.creds.Certificate.assert_not_called()

    def test_existing_app_with_the_wrong_project_is_rejected_not_repaired(self):
        for env, name, wrong in (("development", "mcpa-development", PROD),
                                 ("production", "mcpa-production", DEV)):
            with self.subTest(env=env):
                self.admin.apps[name] = FakeApp(wrong)
                self.set_env(**{SEL: env, JSON_ENV: prod_json()})
                with self.assertRaises(fb.FirebaseConfigurationError):
                    fb.get_firebase_app()
        self.assertEqual(self.admin.init_calls, [])
        self.assertEqual(self.admin.apps["mcpa-development"].project_id, PROD)

    def test_existing_app_without_a_project_is_rejected(self):
        self.admin.apps["mcpa-development"] = FakeApp(None)
        self.set_env(**{SEL: "development"})
        with self.assertRaises(fb.FirebaseConfigurationError):
            fb.get_firebase_app()

    def test_only_the_selected_named_app_is_ever_requested(self):
        self.admin.apps["[DEFAULT]"] = FakeApp("some-other-project")
        self.admin.apps["mcpa-production"] = FakeApp(PROD)
        self.set_env(**{SEL: "development"})
        fb.get_firebase_app()
        self.assertEqual(set(self.admin.get_calls), {"mcpa-development"})
        self.assertEqual([c[2] for c in self.admin.init_calls], ["mcpa-development"])

    def test_second_call_reuses_the_first_app(self):
        self.set_env(**{SEL: "development"})
        first = fb.get_firebase_app()
        second = fb.get_firebase_app()
        self.assertIs(first, second)
        self.assertEqual(len(self.admin.init_calls), 1)

    def test_duplicate_initialisation_race_rejects_unowned_app(self):
        self.admin.race = True
        self.set_env(**{SEL: "development"})
        with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
            fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception)
        self.assertNotIn("mcpa-development", fb._OWNED_APPS)

    def test_initialisation_failure_does_not_leak(self):
        self.admin.init_error = RuntimeError(SECRET)
        self.set_env(**{SEL: "development"})
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                fb.get_firebase_app()
        self.assert_fixed_error(ctx.exception)
        self.assertNotIn(SECRET, "\n".join(logs.output) + repr(ctx.exception))


class FirestoreTests(Base):
    def test_firestore_uses_the_selected_named_app(self):
        self.set_env(**{SEL: "development"})
        client = fb.get_firestore_client()
        app = fb.get_firebase_app()
        self.assertIs(self.fs.calls[0], app)
        self.assertEqual(client.project, DEV)

    def test_firestore_client_project_mismatch_is_rejected(self):
        self.fs.use_override, self.fs.override = True, PROD
        self.set_env(**{SEL: "development"})
        with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
            fb.get_firestore_client()
        self.assert_fixed_error(ctx.exception)

    def test_firestore_failure_does_not_leak(self):
        self.fs.error = RuntimeError(SECRET)
        self.set_env(**{SEL: "development"})
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            with self.assertRaises(fb.FirebaseConfigurationError) as ctx:
                fb.get_firestore_client()
        self.assertNotIn(SECRET, "\n".join(logs.output) + repr(ctx.exception))

    def test_public_interface_is_unchanged(self):
        self.assertEqual(list(inspect.signature(fb.get_firestore_client).parameters), [])


class NoFallbackTests(Base):
    def test_failed_development_never_tries_production(self):
        self.adc.return_value = (mock.sentinel.adc_credentials, None)
        self.set_env(**{SEL: "development", JSON_ENV: prod_json()})
        with self.assertRaises(fb.FirebaseConfigurationError):
            fb.get_firestore_client()
        self.assert_nothing_initialised()
        self.assertEqual(self.admin.get_calls, ["mcpa-development"])

    def test_failed_production_never_tries_adc(self):
        self.set_env(**{SEL: "production", JSON_ENV: "not json " + SECRET})
        with self.assertLogs(LOGGER, level="WARNING"):
            with self.assertRaises(fb.FirebaseConfigurationError):
                fb.get_firestore_client()
        self.adc.assert_not_called()
        self.assertEqual(self.admin.get_calls, ["mcpa-production"])
class CaseGuardSeparationTests(Base):
    def guard_env(self, **extra):
        env = {"MCPA_CASE_ENVIRONMENT": "development", "MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID": DEV}
        env.update(extra)
        return env

    def test_production_client_is_rejected_by_the_unchanged_case_guard(self):
        self.set_env(**{SEL: "production", JSON_ENV: prod_json()})
        client = fb.get_firestore_client()
        with self.assertRaises(ProjectIsolationError):
            verify_development_project(client, self.guard_env())

    def test_development_client_passes_when_case_settings_match(self):
        self.set_env(**{SEL: "development"})
        verify_development_project(fb.get_firestore_client(), self.guard_env())

    def test_selectors_are_not_coupled(self):
        self.set_env(**{SEL: "development", "MCPA_CASE_ENVIRONMENT": "production"})
        self.assertEqual(fb.get_firebase_app().project_id, DEV)
        with self.assertRaises(ProjectIsolationError):
            verify_development_project(fb.get_firestore_client(),
                                       {"MCPA_CASE_ENVIRONMENT": "production",
                                        "MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID": DEV})


class SourceBoundaryTests(unittest.TestCase):
    def test_every_initialize_app_call_names_its_app_and_default_app_is_unused(self):
        tree = ast.parse(inspect.getsource(fb))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", None) == "initialize_app"]
        self.assertGreaterEqual(len(calls), 1)
        for call in calls:
            self.assertIn("name", [k.arg for k in call.keywords])
        source = inspect.getsource(fb)
        self.assertNotIn("_apps", source)
        self.assertNotIn("firestore.client()", source)


if __name__ == "__main__":
    unittest.main()
