"""HTTP-level tests for backend/app/cases/routes.py (standard library unittest).

A test-built FastAPI app includes the real router. Identity is faked by
overriding get_current_user; the authorization gates are the real ones.
No Firebase, no Firestore, no network.

Run from backend/:
    python3 -m unittest tests.test_case_routes -v
"""

import json
import unittest
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import app.cases.routes as routes
from app.auth.authorization import require_registered_user, require_verified_email
from app.auth.dependencies import get_current_user
from app.cases.security import OWNER_VISIBLE_FIELDS
from app.cases.service import CaseService, CaseServiceConfig
from tests.case_test_support import (
    EMERGENCY_MARKER,
    QUESTION,
    READY_CONFIG,
    SECRET,
    TOKENS,
    USER_A,
    USER_B,
    FakeClient,
    bearer,
    fake_detector,
    make_repository,
)

BASE = "/api/v1/cases"


def fake_current_user(authorization: Optional[str] = Header(default=None)):
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication failed.", headers={"WWW-Authenticate": "Bearer"})
    user = TOKENS.get(authorization[len("Bearer "):])
    if user is None:
        raise HTTPException(401, "Authentication failed.", headers={"WWW-Authenticate": "Bearer"})
    return user


def payload(**overrides):
    data = {"question": QUESTION, "language": "en", "trigger": "user_requested", "consent": True, "consent_version": "mcpa-consent-v1"}
    data.update(overrides)
    return data


def walk(dependant: Dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from walk(sub)


class RouteTestBase(unittest.TestCase):
    def setUp(self):
        self.store = FakeClient()
        self.config = READY_CONFIG
        self.app = FastAPI()
        self.app.include_router(routes.router)
        self.app.dependency_overrides[get_current_user] = fake_current_user
        self.app.dependency_overrides[routes.get_case_repository] = lambda: make_repository(self.store)
        self.app.dependency_overrides[routes.get_case_config] = lambda: self.config
        self.app.dependency_overrides[routes.get_emergency_detector] = lambda: fake_detector
        self.http = TestClient(self.app)

    def tearDown(self):
        self.http.close()

    def create(self, token="tok-a", **overrides):
        return self.http.post(BASE, json=payload(**overrides), headers=bearer(token))


class RegistrationTests(RouteTestBase):
    def test_three_routes_are_registered(self):
        found = {(r.path, m) for r in routes.router.routes if isinstance(r, APIRoute) for m in r.methods}
        self.assertEqual(
            found,
            {(BASE, "POST"), (BASE, "GET"), (BASE + "/{case_id}", "GET")},
        )

    def test_every_case_route_requires_the_verified_email_gate(self):
        for route in routes.router.routes:
            if isinstance(route, APIRoute):
                with self.subTest(path=route.path, methods=sorted(route.methods)):
                    self.assertIn(require_verified_email, list(walk(route.dependant)))
                    self.assertIn(get_current_user, list(walk(route.dependant)))


class RealAuthenticationTests(unittest.TestCase):
    """No get_current_user override: the real 401 behaviour for missing credentials."""

    def setUp(self):
        self.store = FakeClient()
        self.app = FastAPI()
        self.app.include_router(routes.router)
        self.app.dependency_overrides[routes.get_case_repository] = lambda: make_repository(self.store)
        self.app.dependency_overrides[routes.get_case_config] = lambda: READY_CONFIG
        self.app.dependency_overrides[routes.get_emergency_detector] = lambda: fake_detector
        self.http = TestClient(self.app)

    def tearDown(self):
        self.http.close()

    def test_missing_or_non_bearer_credentials_give_401(self):
        requests = [
            ("post", BASE, {"json": payload()}),
            ("get", BASE, {}),
            ("get", BASE + "/" + "c" * 32, {}),
            ("post", BASE, {"json": payload(), "headers": {"Authorization": "Basic abc"}}),
            ("get", BASE, {"headers": {"Authorization": "Bearer"}}),
        ]
        for method, url, kwargs in requests:
            with self.subTest(method=method, url=url, headers=kwargs.get("headers")):
                response = getattr(self.http, method)(url, **kwargs)
                self.assertEqual(response.status_code, 401)
                self.assertIn("Bearer", response.headers.get("www-authenticate", ""))
        self.assertEqual(self.store.calls, 0)


class AuthorizationTests(RouteTestBase):
    def test_anonymous_users_get_registration_error_on_every_route(self):
        for token in ("tok-anon", "tok-anon-verified"):
            for method, url in (("post", BASE), ("get", BASE), ("get", BASE + "/" + "c" * 32)):
                with self.subTest(token=token, method=method, url=url):
                    kwargs = {"json": payload()} if method == "post" else {}
                    response = getattr(self.http, method)(url, headers=bearer(token), **kwargs)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json(), {"detail": "Registered account required."})
        self.assertEqual(self.store.calls, 0)

    def test_unverified_email_is_rejected_on_every_route(self):
        for method, url in (("post", BASE), ("get", BASE), ("get", BASE + "/" + "c" * 32)):
            with self.subTest(method=method, url=url):
                kwargs = {"json": payload()} if method == "post" else {}
                response = getattr(self.http, method)(url, headers=bearer("tok-unverified"), **kwargs)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"detail": "Verified email required."})
        self.assertEqual(self.store.calls, 0)

    def test_gate_order_registration_before_email(self):
        route = next(
            r for r in routes.router.routes
            if isinstance(r, APIRoute)
            and r.path == BASE
            and "POST" in r.methods
        )

        verified = next(
            d for d in route.dependant.dependencies
            if d.call is require_verified_email
        )
        registered = next(
            d for d in verified.dependencies
            if d.call is require_registered_user
        )
        current_user = next(
            d for d in registered.dependencies
            if d.call is get_current_user
        )

        self.assertIs(verified.call, require_verified_email)
        self.assertIs(registered.call, require_registered_user)
        self.assertIs(current_user.call, get_current_user)


class CreateAndReadTests(RouteTestBase):
    def test_create_returns_201_and_allow_listed_body(self):
        response = self.create()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(set(body), set(OWNER_VISIBLE_FIELDS))
        self.assertEqual(body["status"], "submitted")
        text = json.dumps(body)
        for private in (USER_A.uid, QUESTION, "mcpa-consent-v1"):
            self.assertNotIn(private, text)

    def test_stale_consent_version_is_rejected(self):
        response = self.create(consent_version="old-consent-version")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json(),
            {"detail": "Consent notice changed. Review the current notice and try again."},
        )
        self.assertEqual(self.store.store, {})

    def test_owner_comes_from_token_and_server_fields_are_server_made(self):
        case_id = self.create().json()["case_id"]
        doc = self.store.store[case_id]
        self.assertEqual(doc["owner_uid"], USER_A.uid)
        self.assertRegex(case_id, r"^[0-9a-f]{32}$")

    def test_client_cannot_set_server_managed_fields(self):
        extras = {
            "owner_uid": USER_B.uid, "case_id": "e" * 32, "status": "closed",
            "emergency_flag": True, "created_at": "2020-01-01T00:00:00Z",
            "name": "A Person", "phone": "0000",
        }
        for key, value in extras.items():
            with self.subTest(extra=key):
                response = self.http.post(BASE, json=payload(**{key: value}), headers=bearer("tok-a"))
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"detail": "Invalid request."})
        self.assertEqual(self.store.store, {})

    def test_owner_can_get_own_case(self):
        case_id = self.create().json()["case_id"]
        response = self.http.get(f"{BASE}/{case_id}", headers=bearer("tok-a"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["case_id"], case_id)
        self.assertEqual(set(response.json()), set(OWNER_VISIBLE_FIELDS))

    def test_other_user_gets_the_same_404_as_missing_and_malformed(self):
        case_id = self.create().json()["case_id"]
        foreign = self.http.get(f"{BASE}/{case_id}", headers=bearer("tok-b"))
        missing = self.http.get(f"{BASE}/{'f' * 32}", headers=bearer("tok-a"))
        malformed = self.http.get(f"{BASE}/not-a-valid-id", headers=bearer("tok-a"))
        for response in (foreign, missing, malformed):
            self.assertEqual(response.status_code, 404)
        self.assertEqual(foreign.json(), missing.json())
        self.assertEqual(foreign.json(), malformed.json())
        self.assertEqual(foreign.json(), {"detail": "Case not found."})

    def test_list_returns_only_the_callers_cases(self):
        id_a = self.create("tok-a").json()["case_id"]
        id_b = self.create("tok-b").json()["case_id"]
        list_a = self.http.get(BASE, headers=bearer("tok-a")).json()
        list_b = self.http.get(BASE, headers=bearer("tok-b")).json()
        self.assertEqual([c["case_id"] for c in list_a], [id_a])
        self.assertEqual([c["case_id"] for c in list_b], [id_b])
        for item in list_a + list_b:
            self.assertEqual(set(item), set(OWNER_VISIBLE_FIELDS))

    def test_owner_uid_query_parameter_is_ignored(self):
        self.create("tok-a")
        response = self.http.get(BASE, params={"owner_uid": USER_A.uid}, headers=bearer("tok-b"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_reviewer_like_account_is_just_another_user(self):
        case_id = self.create().json()["case_id"]
        self.assertEqual(self.http.get(f"{BASE}/{case_id}", headers=bearer("tok-b")).status_code, 404)
        self.assertEqual(self.http.get(BASE, headers=bearer("tok-b"), params={"role": "reviewer"}).json(), [])

    def test_duplicate_case_id_returns_409(self):
        def dup_service():
            return CaseService(
                make_repository(self.store),
                config_provider=lambda: READY_CONFIG,
                id_factory=lambda: "d" * 32,
                emergency_detector=fake_detector,
            )

        self.app.dependency_overrides[routes.get_case_service] = dup_service
        self.assertEqual(self.create().status_code, 201)
        response = self.create()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"detail": "Case already exists."})


class EmergencyTests(RouteTestBase):
    def test_server_detection_sets_flag_and_trigger(self):
        body = self.create(question=EMERGENCY_MARKER + " now", trigger="user_requested").json()
        self.assertIs(body["emergency_flag"], True)
        self.assertEqual(body["trigger"], "emergency_detected")

    def test_client_emergency_hint_is_downgraded(self):
        body = self.create(trigger="emergency_detected").json()
        self.assertIs(body["emergency_flag"], False)
        self.assertEqual(body["trigger"], "user_requested")


class GateConfigTests(RouteTestBase):
    def test_disabled_storage_gives_503_and_never_touches_firestore(self):
        self.config = CaseServiceConfig()
        for method, url in (("post", BASE), ("get", BASE), ("get", BASE + "/" + "c" * 32)):
            with self.subTest(method=method, url=url):
                kwargs = {"json": payload()} if method == "post" else {}
                response = getattr(self.http, method)(url, headers=bearer("tok-a"), **kwargs)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "Case service is unavailable."})
        self.assertEqual(self.store.calls, 0)

    def test_missing_consent_or_retention_blocks_create_only(self):
        for config in (CaseServiceConfig(True, None, "r1"), CaseServiceConfig(True, "c1", None), CaseServiceConfig(True, "draft-v0", "r1")):
            with self.subTest(config=config):
                self.config = config
                self.assertEqual(self.create().status_code, 503)
                self.assertEqual(self.http.get(BASE, headers=bearer("tok-a")).status_code, 200)
        self.assertEqual(self.store.store, {})


class SafeErrorTests(RouteTestBase):
    def assert_clean(self, text):
        for private in (SECRET, QUESTION, USER_A.uid, "tok-a"):
            self.assertNotIn(private, text)

    def test_validation_errors_do_not_echo_input(self):
        secret_question = "SECRET-HEALTH-TEXT " + "x" * 600
        bad_bodies = [
            payload(question=secret_question),
            payload(consent=False),
            {"question": "SECRET-HEALTH-TEXT"},
        ]
        for body in bad_bodies:
            with self.subTest(keys=sorted(body)):
                response = self.http.post(BASE, json=body, headers=bearer("tok-a"))
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"detail": "Invalid request."})
                self.assertNotIn("SECRET-HEALTH-TEXT", response.text)

    def test_invalid_json_is_sanitised(self):
        response = self.http.post(
            BASE, content=b'{"question": "SECRET-HEALTH-TEXT", ', headers={**bearer("tok-a"), "Content-Type": "application/json"}
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("SECRET-HEALTH-TEXT", response.text)

    def test_storage_failure_gives_generic_503_without_leaks(self):
        self.store.fail_with = RuntimeError(SECRET)
        with self.assertLogs(level="WARNING") as logs:
            response = self.create()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Case service is unavailable."})
        self.assert_clean(response.text)
        self.assert_clean("\n".join(logs.output))

    def test_unauthenticated_validation_does_not_leak_either(self):
        response = self.http.post(BASE, json=payload(question="SECRET-HEALTH-TEXT"))
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("SECRET-HEALTH-TEXT", response.text)


if __name__ == "__main__":
    unittest.main()
