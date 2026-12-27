"""Stage 3A admin authorization and public-access regression tests.

Run from backend/:
    python -m unittest tests.test_admin_auth -v

No network: token verification and the AI handler are replaced.
"""

import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import main
from app.ai.schemas import CPAResponse
from app.auth import admin, reviewer
from app.auth.tokens import AuthServiceUnavailableError

ADMIN_PATH = "/api/v1/admin/me"
REVIEWER_PATH = "/api/v1/reviewer/me"
AI_PATH = "/api/v1/ai/query"
AUTH = {"Authorization": "Bearer token"}


def claims(uid, verified=True, provider="password"):
    return lambda token: {
        "uid": uid,
        "email_verified": verified,
        "firebase": {"sign_in_provider": provider},
    }


def failing(exc):
    def verify(token):
        raise exc

    return verify


def calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from calls(sub)


class AdminTestCase(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(
            os.environ, {"MCPA_ADMIN_UID": "adm", "MCPA_REVIEWER_UID": "rev"}
        )
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(main.app.dependency_overrides.clear)
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def use(self, verifier):
        main.app.dependency_overrides[admin.get_admin_verifier] = lambda: verifier
        main.app.dependency_overrides[reviewer.get_revocation_verifier] = lambda: verifier


class AdminAccessTests(AdminTestCase):
    def test_administrator_gets_minimal_response(self):
        self.use(claims("adm"))
        response = self.client.get(ADMIN_PATH, headers=AUTH)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"admin": True})
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_missing_or_malformed_credentials(self):
        self.use(claims("adm"))
        for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer"}):
            with self.subTest(headers=headers):
                response = self.client.get(ADMIN_PATH, headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertIn("Bearer", response.headers.get("www-authenticate", ""))

    def test_rejected_tokens(self):
        for name in ("InvalidIdTokenError", "ExpiredIdTokenError",
                     "RevokedIdTokenError", "UserDisabledError"):
            with self.subTest(name=name):
                self.use(failing(type(name, (Exception,), {})("secret detail")))
                response = self.client.get(ADMIN_PATH, headers=AUTH)
                self.assertEqual(response.status_code, 401)
                self.assertNotIn("secret", response.text)

    def test_authentication_infrastructure_unavailable(self):
        self.use(failing(AuthServiceUnavailableError()))
        self.assertEqual(self.client.get(ADMIN_PATH, headers=AUTH).status_code, 503)

    def test_other_accounts_are_denied(self):
        cases = {
            "ordinary": claims("someone"),
            "reviewer": claims("rev"),
            "unverified": claims("adm", verified=False),
            "anonymous": claims("adm", provider="anonymous"),
        }
        for name, verifier in cases.items():
            with self.subTest(name=name):
                self.use(verifier)
                response = self.client.get(ADMIN_PATH, headers=AUTH)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"detail": "Admin access denied."})

    def test_missing_or_invalid_configuration_fails_closed(self):
        self.use(claims("adm"))
        for value in (None, "", " adm ", "a b", "x" * 129):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop("MCPA_ADMIN_UID", None)
                else:
                    os.environ["MCPA_ADMIN_UID"] = value
                self.assertEqual(self.client.get(ADMIN_PATH, headers=AUTH).status_code, 503)
                self.assertEqual(self.client.get(ADMIN_PATH).status_code, 401)

    def test_revocation_checking_is_requested(self):
        from firebase_admin import auth

        seen = {}
        with mock.patch("app.core.firebase.get_firebase_app", return_value=object()), \
                mock.patch.object(auth, "verify_id_token",
                                  side_effect=lambda token, **kw: seen.update(kw)):
            admin.get_admin_verifier()("token")
        self.assertIs(seen["check_revoked"], True)


class SeparationAndPublicAccessTests(AdminTestCase):
    def test_admin_is_not_a_reviewer(self):
        self.use(claims("adm"))
        self.assertEqual(self.client.get(REVIEWER_PATH, headers=AUTH).status_code, 403)

    def test_reviewer_access_is_unchanged(self):
        self.use(claims("rev"))
        self.assertEqual(self.client.get(REVIEWER_PATH, headers=AUTH).status_code, 200)

    def test_ask_mcpa_stays_public(self):
        os.environ.pop("MCPA_ADMIN_UID", None)
        answer = CPAResponse(status="success", source="system", answer="ok")
        with mock.patch.object(main, "process_question",
                               new=mock.AsyncMock(return_value=answer)):
            for headers in ({}, {"Authorization": "Bearer not-a-real-token"}):
                with self.subTest(headers=headers):
                    response = self.client.post(
                        AI_PATH, headers=headers, json={"question": "What is FBS?"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json(), answer.model_dump())

    def test_ask_mcpa_has_no_admin_dependency(self):
        routes = [r for r in main.app.routes if getattr(r, "path", None) == AI_PATH]
        self.assertTrue(routes)
        for route in routes:
            used = set(calls(route.dependant))
            self.assertFalse({admin.require_admin, reviewer.require_reviewer} & used)
        self.assertEqual(main.app.router.dependencies, [])

    def test_patient_case_routes_still_require_sign_in(self):
        self.assertEqual(self.client.get("/api/v1/cases").status_code, 401)


if __name__ == "__main__":
    unittest.main()
