"""Every production construction path of the case repository is project-guarded.

Exercises the real constructors and routes.get_case_repository(), and scans
the production sources so no unguarded repository can be added by accident.
Fakes only. Run from backend/:
    python3 -m unittest tests.test_case_repository_construction_paths -v
"""
import ast
import contextlib
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import app.cases.routes as routes
from app.cases.repository import CaseRepositoryError, FirestoreCaseRepository
from app.core.project_guard import (
    ENV_ALLOWED_PROJECT, ENV_ENVIRONMENT, ProjectIsolationError,
    verify_development_project,
)
from tests.case_repo_fakes import DEV, GOOD_ENV, NOW, OWNER, PROD, Client, make_record

BACKEND = Path(__file__).resolve().parents[1]
REPO_FILE = (BACKEND / "app" / "cases" / "repository.py").resolve()
REPO_NAME = "FirestoreCaseRepository"

BAD_SCENARIOS = {
    "production_project": (PROD, GOOD_ENV),
    "missing_client_project": (None, GOOD_ENV),
    "no_env": (DEV, {}),
    "production_env": (DEV, {ENV_ENVIRONMENT: "production", ENV_ALLOWED_PROJECT: DEV}),
    "missing_allowed_project": (DEV, {ENV_ENVIRONMENT: "development"}),
}
OPERATIONS = {
    "create": lambda r: r.create_case(make_record(), OWNER),
    "get": lambda r: r.get_case_for_owner("a" * 32, OWNER),
    "list": lambda r: r.list_cases_for_owner(OWNER),
}


def builders(client):
    return {
        "default_constructor": lambda: FirestoreCaseRepository(),
        "clock_only": lambda: FirestoreCaseRepository(clock=lambda: NOW),
        "injected_factory": lambda: FirestoreCaseRepository(client_factory=lambda: client),
        "injected_factory_with_none_guard": lambda: FirestoreCaseRepository(
            client_factory=lambda: client, project_guard=None
        ),
        "routes_provider": lambda: routes.get_case_repository(),
    }


@contextlib.contextmanager
def environment(client, env):
    module = types.ModuleType("app.core.firebase")
    module.get_firestore_client = mock.Mock(return_value=client)
    with mock.patch.dict(sys.modules, {"app.core.firebase": module}), \
            mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(routes, "_repository", None, create=True):
        yield


class ProductionPathGuardTests(unittest.TestCase):
    def test_bad_configuration_is_rejected_on_every_path_and_operation(self):
        for scenario, (project, env) in BAD_SCENARIOS.items():
            for op_name, op in OPERATIONS.items():
                for path_name in builders(Client()):
                    with self.subTest(scenario=scenario, operation=op_name, path=path_name):
                        client = Client(project)
                        build = builders(client)[path_name]
                        routes_path = path_name == "routes_provider"
                        expected = Exception if routes_path else CaseRepositoryError
                        logs = (contextlib.nullcontext() if routes_path
                                else self.assertLogs("app.cases.repository", level="WARNING"))
                        with environment(client, env), logs:
                            with self.assertRaises(expected):
                                op(build())
                        self.assertEqual(client.collection_calls, 0)
                        self.assertEqual(client.store, {})

    def test_matching_development_project_works_on_every_path(self):
        for path_name in builders(Client()):
            with self.subTest(path=path_name):
                client = Client(DEV)
                with environment(client, GOOD_ENV):
                    repo = builders(client)[path_name]()
                    view = repo.create_case(make_record(), OWNER)
                    self.assertEqual(view["case_id"], "a" * 32)
                    self.assertEqual(repo.get_case_for_owner("a" * 32, OWNER)["case_id"], "a" * 32)
                    self.assertEqual(len(repo.list_cases_for_owner(OWNER)), 1)
                self.assertEqual(len(client.store), 1)

    def test_long_lived_repository_is_rechecked_when_the_project_changes(self):
        for path_name in builders(Client()):
            with self.subTest(path=path_name):
                client = Client(DEV)
                with environment(client, GOOD_ENV):
                    repo = builders(client)[path_name]()
                    repo.create_case(make_record(), OWNER)
                    calls_before = client.collection_calls
                    client.project = PROD  # same repository object, new project
                    routes_path = path_name == "routes_provider"
                    logs = (contextlib.nullcontext() if routes_path
                            else self.assertLogs("app.cases.repository", level="WARNING"))
                    with logs, self.assertRaises(CaseRepositoryError):
                        repo.list_cases_for_owner(OWNER)
                self.assertEqual(client.collection_calls, calls_before)


class TestOnlyMechanismTests(unittest.TestCase):
    def test_every_normal_constructor_uses_the_real_guard(self):
        client = Client()
        for name, build in builders(client).items():
            if name == "routes_provider":
                continue
            with self.subTest(path=name):
                self.assertIs(build()._project_guard, verify_development_project)

    def test_explicit_none_guard_does_not_disable_the_guard(self):
        repo = FirestoreCaseRepository(client_factory=lambda: Client(PROD), project_guard=None)
        with environment(Client(PROD), GOOD_ENV), self.assertLogs("app.cases.repository", level="WARNING"):
            with self.assertRaises(CaseRepositoryError):
                repo.list_cases_for_owner(OWNER)

    def test_for_tests_is_the_only_unguarded_path(self):
        client = Client(project=None)
        repo = FirestoreCaseRepository.for_tests(lambda: client, clock=lambda: NOW)
        self.assertIsNot(repo._project_guard, verify_development_project)
        with mock.patch.dict(os.environ, {}, clear=True):
            repo.create_case(make_record(), OWNER)
        self.assertEqual(len(client.store), 1)

    def test_an_explicit_custom_guard_is_honoured(self):
        def deny(_client):
            raise ProjectIsolationError()

        client = Client()
        repo = FirestoreCaseRepository(client_factory=lambda: client, project_guard=deny)
        with self.assertLogs("app.cases.repository", level="WARNING"):
            with self.assertRaises(CaseRepositoryError):
                repo.list_cases_for_owner(OWNER)
        self.assertEqual(client.collection_calls, 0)


def _aliases(tree):
    names = {REPO_NAME}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == REPO_NAME and alias.asname:
                    names.add(alias.asname)
    return names


def _repo_calls(tree):
    names = _aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Name) and func.id in names) or (
                isinstance(func, ast.Attribute) and func.attr in names
            ):
                yield node

def _production_files():
    files = [BACKEND / "main.py"]
    files += [p for p in (BACKEND / "app").rglob("*.py") if "__pycache__" not in p.parts]
    return [p for p in files if p.is_file() and p.resolve() != REPO_FILE]


class ProductionInventoryTests(unittest.TestCase):
    def test_no_production_code_builds_an_unguarded_repository(self):
        violations = []
        for path in _production_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for call in _repo_calls(tree):
                if call.args or call.keywords:
                    violations.append(f"{path.relative_to(BACKEND)}:{call.lineno} constructor arguments")
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "for_tests":
                    violations.append(f"{path.relative_to(BACKEND)}:{node.lineno} for_tests")
        self.assertEqual(violations, [])

    def test_scan_is_not_vacuous(self):
        total = sum(
            1
            for path in _production_files()
            for call in _repo_calls(ast.parse(path.read_text(encoding="utf-8")))
            if not call.args and not call.keywords
        )
        self.assertGreaterEqual(total, 1)


if __name__ == "__main__":
    unittest.main()
