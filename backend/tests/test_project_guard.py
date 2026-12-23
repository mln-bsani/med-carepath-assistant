"""Tests for app.core.project_guard. Run from backend/:
    python3 -m unittest tests.test_project_guard -v
"""
import ast
import inspect
import types
import unittest

import app.core.project_guard as guard
from app.core.project_guard import (
    ENV_ALLOWED_PROJECT, ENV_ENVIRONMENT, ProjectIsolationError,
    verify_development_project,
)

DEV = "dev-project-test"
PROD = "prod-project-SECRET"
ENV = {ENV_ENVIRONMENT: "development", ENV_ALLOWED_PROJECT: DEV}


def client(project):
    return types.SimpleNamespace(project=project)


class GuardTests(unittest.TestCase):
    def test_matching_development_project_passes(self):
        self.assertIsNone(verify_development_project(client(DEV), ENV))

    def test_whitespace_in_configured_id_is_trimmed(self):
        env = dict(ENV, **{ENV_ALLOWED_PROJECT: "  " + DEV + " "})
        verify_development_project(client(DEV), env)

    def test_mismatch_and_production_are_rejected(self):
        for project in (PROD, DEV + "x", DEV.upper(), " " + DEV):
            with self.subTest(project=project):
                with self.assertRaises(ProjectIsolationError):
                    verify_development_project(client(project), ENV)

    def test_missing_or_invalid_actual_project_rejected(self):
        for project in (None, "", "   ", 5, [DEV], b"x"):
            with self.subTest(project=repr(project)):
                with self.assertRaises(ProjectIsolationError):
                    verify_development_project(client(project), ENV)
        with self.assertRaises(ProjectIsolationError):
            verify_development_project(object(), ENV)

    def test_missing_or_blank_allowed_project_rejected(self):
        for value in (None, "", "   "):
            env = {ENV_ENVIRONMENT: "development"}
            if value is not None:
                env[ENV_ALLOWED_PROJECT] = value
            with self.subTest(value=repr(value)):
                with self.assertRaises(ProjectIsolationError):
                    verify_development_project(client(DEV), env)

    def test_environment_must_be_exactly_development(self):
        for value in (None, "", "production", "prod", "Development", " development", "staging"):
            env = {ENV_ALLOWED_PROJECT: DEV}
            if value is not None:
                env[ENV_ENVIRONMENT] = value
            with self.subTest(value=repr(value)):
                with self.assertRaises(ProjectIsolationError):
                    verify_development_project(client(DEV), env)

    def test_empty_environment_rejected(self):
        with self.assertRaises(ProjectIsolationError):
            verify_development_project(client(DEV), {})

    def test_exploding_client_attribute_fails_closed(self):
        class Boom:
            @property
            def project(self):
                raise RuntimeError("boom")

        with self.assertRaises(ProjectIsolationError):
            verify_development_project(Boom(), ENV)

    def test_no_caching_project_change_is_caught(self):
        c = client(DEV)
        verify_development_project(c, ENV)
        c.project = PROD
        with self.assertRaises(ProjectIsolationError):
            verify_development_project(c, ENV)

    def test_errors_never_contain_project_ids(self):
        with self.assertRaises(ProjectIsolationError) as ctx:
            verify_development_project(client(PROD), ENV)
        text = str(ctx.exception) + repr(ctx.exception)
        self.assertNotIn(PROD, text)
        self.assertNotIn(DEV, text)
        self.assertEqual(str(ctx.exception), "Firebase project check failed.")

    def test_module_imports_no_firebase(self):
        tree = ast.parse(inspect.getsource(guard))
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                names.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module:
                names.add(n.module)
        for name in names:
            self.assertFalse(name.startswith(("firebase", "google")), name)
if __name__ == "__main__":
    unittest.main()
