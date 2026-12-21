"""Unit tests for backend/app/auth/authorization.py (standard library unittest).

Uses a minimal FastAPI app and dependency overrides. No Firebase, no
network, no real tokens, no real user data.

Run from the backend/ directory:
    python3 -m unittest tests.test_auth_authorization -v
"""

import unittest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import app.auth.authorization as authorization
from app.auth.authorization import (
    REGISTERED_REQUIRED_DETAIL,
    VERIFIED_EMAIL_REQUIRED_DETAIL,
    require_registered_user,
    require_verified_email,
)
from app.auth.dependencies import get_current_user
from app.auth.tokens import AuthenticatedUser

UID = "test-uid-SENSITIVE-123"
EMAIL = "someone@example.invalid"
TOKEN = "SECRET.TOKEN.VALUE"


def make_user(is_anonymous=False, email_verified=True):
    return AuthenticatedUser(
        uid=UID, is_anonymous=is_anonymous, email_verified=email_verified
    )


class GateTestBase(unittest.TestCase):
    """Builds a tiny app exposing both gates, with get_current_user faked."""

    def setUp(self):
        self.app = FastAPI()
        self.current = make_user()
        self.seen = {}

        def fake_current_user():
            return self.current

        self.app.dependency_overrides[get_current_user] = fake_current_user

        @self.app.get("/registered")
        def registered(user: AuthenticatedUser = Depends(require_registered_user)):
            self.seen["registered"] = user
            return {"ok": True}

        @self.app.get("/verified")
        def verified(user: AuthenticatedUser = Depends(require_verified_email)):
            self.seen["verified"] = user
            return {"ok": True}

        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()

    def use(self, **kwargs):
        self.current = make_user(**kwargs)


class RegistrationGateTests(GateTestBase):
    def test_registered_user_passes(self):
        self.use(is_anonymous=False, email_verified=False)
        response = self.client.get("/registered")
        self.assertEqual(response.status_code, 200)

    def test_same_user_object_is_returned(self):
        self.use(is_anonymous=False)
        self.client.get("/registered")
        self.assertIs(self.seen["registered"], self.current)

    def test_anonymous_user_is_rejected_with_403(self):
        self.use(is_anonymous=True)
        response = self.client.get("/registered")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Registered account required."})
        self.assertNotIn("registered", self.seen)

    def test_unexpected_anonymous_values_fail_closed(self):
        for value in (None, 0, "", "false", 1):
            with self.subTest(is_anonymous=repr(value)):
                self.current = AuthenticatedUser(
                    uid=UID, is_anonymous=value, email_verified=True
                )
                self.assertEqual(self.client.get("/registered").status_code, 403)


class EmailGateTests(GateTestBase):
    def test_verified_registered_user_passes(self):
        self.use(is_anonymous=False, email_verified=True)
        response = self.client.get("/verified")
        self.assertEqual(response.status_code, 200)

    def test_same_user_object_is_returned(self):
        self.use(is_anonymous=False, email_verified=True)
        self.client.get("/verified")
        self.assertIs(self.seen["verified"], self.current)

    def test_unverified_registered_user_is_rejected_with_403(self):
        self.use(is_anonymous=False, email_verified=False)
        response = self.client.get("/verified")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"detail": "Verified email required."})
        self.assertNotIn("verified", self.seen)

    def test_unexpected_verified_values_fail_closed(self):
        for value in (None, 0, 1, "", "true", "True"):
            with self.subTest(email_verified=repr(value)):
                self.current = AuthenticatedUser(
                    uid=UID, is_anonymous=False, email_verified=value
                )
                self.assertEqual(self.client.get("/verified").status_code, 403)


class CompositionTests(GateTestBase):
    def test_anonymous_unverified_is_rejected_at_registration_gate_first(self):
        self.use(is_anonymous=True, email_verified=False)
        response = self.client.get("/verified")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], REGISTERED_REQUIRED_DETAIL)
        self.assertNotEqual(response.json()["detail"], VERIFIED_EMAIL_REQUIRED_DETAIL)

    def test_anonymous_verified_is_still_rejected_at_registration_gate(self):
        self.use(is_anonymous=True, email_verified=True)
        response = self.client.get("/verified")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], REGISTERED_REQUIRED_DETAIL)

    def test_email_gate_runs_only_after_registration_gate_passes(self):
        calls = []

        def spy_registered():
            calls.append("registered")
            return make_user(is_anonymous=False, email_verified=False)

        self.app.dependency_overrides[require_registered_user] = spy_registered
        response = self.client.get("/verified")
        self.assertEqual(calls, ["registered"])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], VERIFIED_EMAIL_REQUIRED_DETAIL)

    def test_dependency_wiring(self):
        registered_deps = [d.call for d in self._dependants(require_registered_user)]
        verified_deps = [d.call for d in self._dependants(require_verified_email)]
        self.assertEqual(registered_deps, [get_current_user])
        self.assertEqual(verified_deps, [require_registered_user])

    def _dependants(self, func):
        from fastapi.dependencies.utils import get_dependant

        return get_dependant(path="/x", call=func).dependencies

    def test_get_current_user_is_called_once_per_request(self):
        calls = []

        def counting_current_user():
            calls.append(1)
            return make_user()

        self.app.dependency_overrides[get_current_user] = counting_current_user
        self.assertEqual(self.client.get("/verified").status_code, 200)
        self.assertEqual(len(calls), 1)


class PrivacyTests(GateTestBase):
    def assert_clean(self, text):
        for private in (UID, EMAIL, TOKEN, "Bearer"):
            self.assertNotIn(private, text)

    def test_error_bodies_do_not_expose_user_or_token_details(self):
        scenarios = [
            ("/registered", dict(is_anonymous=True, email_verified=True)),
            ("/verified", dict(is_anonymous=True, email_verified=False)),
            ("/verified", dict(is_anonymous=False, email_verified=False)),
        ]
        for path, kwargs in scenarios:
            with self.subTest(path=path, **kwargs):
                self.use(**kwargs)
                response = self.client.get(
                    path, headers={"Authorization": f"Bearer {TOKEN}"}
                )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(list(response.json()), ["detail"])
                self.assert_clean(response.text)
                self.assert_clean(str(dict(response.headers)))

    def test_error_details_are_fixed_strings(self):
        self.assertEqual(REGISTERED_REQUIRED_DETAIL, "Registered account required.")
        self.assertEqual(VERIFIED_EMAIL_REQUIRED_DETAIL, "Verified email required.")


class ScopeTests(unittest.TestCase):
    def test_module_has_no_firestore_or_firebase_imports(self):
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(authorization))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        for name in imported:
            with self.subTest(module=name):
                self.assertFalse(name.startswith(("firebase", "google")))
                self.assertNotIn("repository", name)


if __name__ == "__main__":
    unittest.main()
