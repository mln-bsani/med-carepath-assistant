"""Public-endpoint boundary tests for the real application (unittest).

Checks that registering the case router did not protect /api/v1/ai/query.
Does not run the app lifespan, and patches process_question so Gemini and
ChromaDB are never called.

Run from backend/:
    python3 -m unittest tests.test_case_routes_public_boundary -v
"""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import main
from app.auth.authorization import require_registered_user, require_verified_email
from app.auth.dependencies import get_current_user

AI_PATH = "/api/v1/ai/query"
CASES_PREFIX = "/api/v1/cases"
AUTH_CALLS = {get_current_user, require_registered_user, require_verified_email}
BACKEND_DIR = Path(__file__).resolve().parents[1]
def walk(dependant: Dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from walk(sub)


def api_routes():
    # FastAPI 0.165 may expose included routers lazily.
    # Include direct app routes and the actual case router definitions.
    direct = [
        r for r in main.app.routes
        if isinstance(r, APIRoute)
    ]
    case_routes = [
        r for r in main.cases_router.routes
        if isinstance(r, APIRoute)
    ]
    return direct + case_routes


class PublicEndpointTests(unittest.TestCase):
    def test_ai_route_exists_and_has_no_auth_dependency(self):
        routes = [r for r in api_routes() if r.path == AI_PATH]
        self.assertTrue(routes)
        for route in routes:
            self.assertFalse(AUTH_CALLS & set(walk(route.dependant)))

    def test_no_global_auth_dependencies_or_middleware(self):
        self.assertEqual(main.app.router.dependencies, [])
        self.assertEqual(getattr(main.app, "dependencies", []), [])
        for middleware in main.app.user_middleware:
            self.assertNotIn("auth", middleware.cls.__name__.lower())

    def test_only_case_routes_use_the_auth_dependencies(self):
        for route in api_routes():
            uses_auth = bool(AUTH_CALLS & set(walk(route.dependant)))
            with self.subTest(path=route.path):
                self.assertEqual(uses_auth, route.path.startswith(CASES_PREFIX))

    def test_case_routes_are_registered_in_the_real_app(self):
        found = {(r.path, m) for r in api_routes() for m in r.methods if r.path.startswith(CASES_PREFIX)}
        self.assertEqual(
            found,
            {(CASES_PREFIX, "POST"), (CASES_PREFIX, "GET"), (CASES_PREFIX + "/{case_id}", "GET")},
        )

    def test_ai_endpoint_is_reachable_without_credentials(self):
        with mock.patch.object(main, "process_question", side_effect=RuntimeError("stub")) as stub:
            client = TestClient(main.app, raise_server_exceptions=False)
            response = client.post(AI_PATH, json={"question": "What is a blood test?"})
        self.assertTrue(stub.called, "The AI handler was not reached without credentials.")
        self.assertNotIn(response.status_code, (401, 403))

    def test_case_routes_in_real_app_reject_missing_credentials(self):
        client = TestClient(main.app, raise_server_exceptions=False)

        requests = [
            ("get", CASES_PREFIX, {}),
            ("get", CASES_PREFIX + "/" + "c" * 32, {}),
            ("post", CASES_PREFIX, {
                "json": {
                    "question": "Test question",
                    "language": "en",
                    "trigger": "user_requested",
                    "consent": True
                }
            }),
        ]

        for method, url, kwargs in requests:
            with self.subTest(method=method, url=url):
                response = getattr(client, method)(url, **kwargs)
                self.assertEqual(response.status_code, 401)
                self.assertIn(
                    "Bearer",
                    response.headers.get("www-authenticate", "")
                )

        client.close()

    def test_other_public_routes_are_not_protected(self):
        for route in api_routes():
            if route.path in ("/", "/health"):
                with self.subTest(path=route.path):
                    self.assertFalse(AUTH_CALLS & set(walk(route.dependant)))


class ImportSafetyTests(unittest.TestCase):
    def test_importing_the_router_does_not_touch_firebase(self):
        code = (
            "import sys, types\n"
            "m = types.ModuleType('app.core.firebase')\n"
            "def boom():\n"
            "    raise RuntimeError('firebase touched')\n"
            "m.get_firestore_client = boom\n"
            "sys.modules['app.core.firebase'] = m\n"
            "import app.cases.routes as r\n"
            "bad = [n for n in sys.modules if n == 'firebase_admin' or n.startswith('firebase_admin.')]\n"
            "assert not bad, bad\n"
            "assert 'app.ai.service' not in sys.modules\n"
            "assert r._repository is None\n"
            "print('OK')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=BACKEND_DIR,
            capture_output=True,
            text=True,
            env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertIn("OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
