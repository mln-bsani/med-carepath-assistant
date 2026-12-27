"""Unit tests for backend/app/auth/tokens.py (standard library unittest).

Fakes only: no Firebase, no network, no real tokens or patient data.

Run from the backend/ directory:
    python3 -m unittest tests.test_auth_tokens -v
"""

import ast
import dataclasses
import inspect
import sys
import types
import unittest
from unittest import mock

import app.auth.tokens as tokens
from app.auth.tokens import (
    MAX_TOKEN_LENGTH,
    AuthenticatedUser,
    AuthenticationError,
    AuthServiceUnavailableError,
    extract_bearer_token,
    verify_bearer_token,
)

LOGGER = "app.auth.tokens"
UID = "verified-uid-123"
TOKEN = "SECRET.TOKEN.VALUE"
HEADER = "Bearer " + TOKEN
SECRET_DETAIL = "SECRET-SDK-DETAIL certs-url uid-leak"
EMAIL = "someone@example.invalid"


def good_claims(**overrides):
    claims = {
        "uid": UID,
        "sub": UID,
        "email": EMAIL,
        "email_verified": True,
        "name": "Test Person",
        "firebase": {"sign_in_provider": "password"},
    }
    claims.update(overrides)
    return claims


_DEFAULT_CLAIMS = object()


def fake_verifier(claims=_DEFAULT_CLAIMS, error=None):
    verifier = mock.Mock()
    if error is not None:
        verifier.side_effect = error
    else:
        verifier.return_value = good_claims() if claims is _DEFAULT_CLAIMS else claims
    return verifier


# Fake exceptions named like Firebase Admin / transport errors on purpose.
class InvalidIdTokenError(Exception):
    pass


class ExpiredIdTokenError(InvalidIdTokenError):
    pass


class RevokedIdTokenError(InvalidIdTokenError):
    pass


class UserDisabledError(Exception):
    pass


class CertificateFetchError(Exception):
    pass


class TransportError(Exception):
    pass


class FirebaseLikeError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


class BearerExtractionTests(unittest.TestCase):
    def test_valid_header(self):
        self.assertEqual(extract_bearer_token(HEADER), TOKEN)

    def test_scheme_is_case_insensitive(self):
        for scheme in ("Bearer", "bearer", "BEARER", "bEaReR"):
            with self.subTest(scheme=scheme):
                self.assertEqual(extract_bearer_token(f"{scheme} abc.def"), "abc.def")

    def test_invalid_headers_rejected(self):
        bad_values = [
            None, "", " ", "Bearer", "Bearer ", "Bearer  ", "Basic abc",
            "Token abc", "abc", "Bearer a b", "Bearer  abc", " Bearer abc",
            "Bearer abc ", "Bearer abc\n", "Bearer\nabc", "Bearer\tabc",
            "Bearer abc\r\n", "Bearer abc\x00", "Bearer \u00e9bc",
            "Bearer abc\u2003", "Bearer\u00a0abc", 123, b"Bearer abc", ["Bearer abc"],
            object(),
        ]
        for bad in bad_values:
            with self.subTest(header=repr(bad)):
                with self.assertRaises(AuthenticationError):
                    extract_bearer_token(bad)

    def test_token_length_boundary(self):
        ok = "a" * MAX_TOKEN_LENGTH
        self.assertEqual(extract_bearer_token("Bearer " + ok), ok)
        with self.assertRaises(AuthenticationError):
            extract_bearer_token("Bearer " + "a" * (MAX_TOKEN_LENGTH + 1))

    def test_huge_header_rejected(self):
        with self.assertRaises(AuthenticationError):
            extract_bearer_token("Bearer " + "a" * 1_000_000)

    def test_error_does_not_contain_header(self):
        with self.assertRaises(AuthenticationError) as ctx:
            extract_bearer_token("Basic " + TOKEN)
        self.assertNotIn(TOKEN, str(ctx.exception) + repr(ctx.exception))


class VerifiedClaimsTests(unittest.TestCase):
    def test_valid_claims_return_user(self):
        verifier = fake_verifier()
        user = verify_bearer_token(HEADER, verifier=verifier)
        self.assertEqual(
            user,
            AuthenticatedUser(uid=UID, is_anonymous=False, email_verified=True),
        )
        verifier.assert_called_once_with(TOKEN)

    def test_result_carries_no_personal_claims(self):
        user = verify_bearer_token(HEADER, verifier=fake_verifier())
        self.assertEqual(
            {f.name for f in dataclasses.fields(user)},
            {"uid", "is_anonymous", "email_verified"},
        )
        text = repr(user) + str(user)
        for private in (EMAIL, "Test Person", TOKEN):
            self.assertNotIn(private, text)

    def test_uid_comes_only_from_verified_claims(self):
        user = verify_bearer_token(
            HEADER, verifier=fake_verifier(good_claims(uid="claims-uid", sub="claims-uid"))
        )
        self.assertEqual(user.uid, "claims-uid")

    def test_sub_may_be_absent(self):
        claims = good_claims()
        del claims["sub"]
        self.assertEqual(verify_bearer_token(HEADER, verifier=fake_verifier(claims)).uid, UID)

    def test_sub_mismatch_rejected(self):
        with self.assertRaises(AuthenticationError):
            verify_bearer_token(HEADER, verifier=fake_verifier(good_claims(sub="someone-else")))

    def test_invalid_uid_rejected(self):
        for bad in (None, "", 5, True, ["x"], "u" * 129, "\ud800"):
            with self.subTest(uid=repr(bad)):
                claims = good_claims(uid=bad)
                claims.pop("sub", None)
                with self.assertRaises(AuthenticationError):
                    verify_bearer_token(HEADER, verifier=fake_verifier(claims))

    def test_missing_uid_rejected(self):
        claims = good_claims()
        del claims["uid"]
        with self.assertRaises(AuthenticationError):
            verify_bearer_token(HEADER, verifier=fake_verifier(claims))

    def test_uid_length_boundary(self):
        uid = "u" * 128
        user = verify_bearer_token(
            HEADER, verifier=fake_verifier(good_claims(uid=uid, sub=uid))
        )
        self.assertEqual(user.uid, uid)

    def test_non_dict_claims_rejected(self):
        for bad in (None, [], "claims", 5, (UID,)):
            with self.subTest(claims=repr(bad)):
                with self.assertRaises(AuthenticationError):
                    verify_bearer_token(HEADER, verifier=fake_verifier(bad))


class ProviderTests(unittest.TestCase):
    def user_for(self, firebase_claim):
        claims = good_claims()
        if firebase_claim is KeyError:
            del claims["firebase"]
        else:
            claims["firebase"] = firebase_claim
        return verify_bearer_token(HEADER, verifier=fake_verifier(claims))

    def test_anonymous_provider(self):
        self.assertTrue(self.user_for({"sign_in_provider": "anonymous"}).is_anonymous)

    def test_registered_providers(self):
        for provider in ("password", "google.com", "phone", "custom"):
            with self.subTest(provider=provider):
                self.assertFalse(self.user_for({"sign_in_provider": provider}).is_anonymous)

    def test_missing_provider_information_fails_closed(self):
        cases = [KeyError, {}, None, "password", 5, [], {"sign_in_provider": None},
                 {"sign_in_provider": ""}, {"sign_in_provider": 5}]
        for case in cases:
            with self.subTest(firebase=repr(case)):
                self.assertTrue(self.user_for(case).is_anonymous)


class EmailVerifiedTests(unittest.TestCase):
    def flag_for(self, value):
        claims = good_claims()
        if value is KeyError:
            del claims["email_verified"]
        else:
            claims["email_verified"] = value
        return verify_bearer_token(HEADER, verifier=fake_verifier(claims)).email_verified

    def test_only_boolean_true_counts(self):
        self.assertIs(self.flag_for(True), True)

    def test_everything_else_is_false(self):
        for value in (False, "true", "True", 1, 1.0, "yes", None, [], {}, KeyError):
            with self.subTest(value=repr(value)):
                self.assertIs(self.flag_for(value), False)


class FailureOutcomeTests(unittest.TestCase):
    def run_failure(self, error):
        with self.assertLogs(LOGGER, level="WARNING"):
            return self.assert_raises_and_return(error)

    def assert_raises_and_return(self, error):
        try:
            verify_bearer_token(HEADER, verifier=fake_verifier(error=error))
        except Exception as exc:  # noqa: BLE001
            return exc
        self.fail("Expected an error.")

    def test_invalid_expired_revoked_are_authentication_errors(self):
        for error in (
            InvalidIdTokenError(SECRET_DETAIL),
            ExpiredIdTokenError(SECRET_DETAIL),
            RevokedIdTokenError(SECRET_DETAIL),
            UserDisabledError(SECRET_DETAIL),
            ValueError(SECRET_DETAIL),
            RuntimeError(SECRET_DETAIL),
            Exception(SECRET_DETAIL),
        ):
            with self.subTest(error=type(error).__name__):
                exc = self.run_failure(error)
                self.assertIs(type(exc), AuthenticationError)

    def test_service_failures_are_unavailable_errors(self):
        for error in (
            CertificateFetchError(SECRET_DETAIL),
            TransportError(SECRET_DETAIL),
            ConnectionError(SECRET_DETAIL),
            TimeoutError(SECRET_DETAIL),
            FirebaseLikeError(SECRET_DETAIL, "UNAVAILABLE"),
            FirebaseLikeError(SECRET_DETAIL, "DEADLINE_EXCEEDED"),
        ):
            with self.subTest(error=type(error).__name__):
                exc = self.run_failure(error)
                self.assertIs(type(exc), AuthServiceUnavailableError)

    def test_invalid_token_is_never_classed_as_outage(self):
        # Even if an invalid-token error carries an outage-looking code.
        class ExpiredWithCode(ExpiredIdTokenError):
            code = "UNAVAILABLE"

        exc = self.run_failure(ExpiredWithCode(SECRET_DETAIL))
        self.assertIs(type(exc), AuthenticationError)

    def test_other_firebase_codes_are_not_outages(self):
        for code in ("INVALID_ARGUMENT", "UNKNOWN", "PERMISSION_DENIED", None, 5):
            with self.subTest(code=code):
                exc = self.run_failure(FirebaseLikeError(SECRET_DETAIL, code))
                self.assertIs(type(exc), AuthenticationError)

    def test_verifier_raising_unavailable_is_passed_through_as_unavailable(self):
        exc = self.assert_raises_and_return(AuthServiceUnavailableError())
        self.assertIs(type(exc), AuthServiceUnavailableError)


class NoVerifierCallTests(unittest.TestCase):
    def test_verifier_not_called_for_bad_headers(self):
        for bad in (None, "", "Bearer", "Basic abc", "Bearer a b", "Bearer " + "a" * 5000, 5):
            with self.subTest(header=repr(bad)[:30]):
                verifier = fake_verifier()
                with self.assertNoLogs(LOGGER, level="DEBUG"):
                    with self.assertRaises(AuthenticationError):
                        verify_bearer_token(bad, verifier=verifier)
                verifier.assert_not_called()


class PrivacyTests(unittest.TestCase):
    def assert_clean(self, text):
        for private in (TOKEN, UID, EMAIL, SECRET_DETAIL, "Test Person"):
            self.assertNotIn(private, text)

    def test_errors_and_logs_never_contain_private_data(self):
        errors = [
            RuntimeError(SECRET_DETAIL + TOKEN + UID + EMAIL),
            ExpiredIdTokenError(SECRET_DETAIL),
            CertificateFetchError(SECRET_DETAIL),
        ]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                with self.assertLogs(LOGGER, level="WARNING") as logs:
                    with self.assertRaises(Exception) as ctx:
                        verify_bearer_token(HEADER, verifier=fake_verifier(error=error))
                self.assert_clean(str(ctx.exception) + repr(ctx.exception))
                self.assert_clean("\n".join(logs.output))
                self.assertIsNone(ctx.exception.__cause__)
                self.assertIsNone(ctx.exception.__context__)

    def test_claim_validation_errors_do_not_leak(self):
        with self.assertRaises(AuthenticationError) as ctx:
            verify_bearer_token(HEADER, verifier=fake_verifier(good_claims(sub="other-sub")))
        self.assert_clean(str(ctx.exception) + repr(ctx.exception))
        self.assertIsNone(ctx.exception.__context__)

    def test_error_messages_are_fixed(self):
        self.assertEqual(str(AuthenticationError()), "Authentication failed.")
        self.assertEqual(
            str(AuthServiceUnavailableError()),
            "Authentication service unavailable."
        )
        self.assertNotIsInstance(AuthenticationError(), AuthServiceUnavailableError)
        self.assertNotIsInstance(AuthServiceUnavailableError(), AuthenticationError)


class DefaultVerifierWiringTests(unittest.TestCase):
    def build_modules(self):
        manager = mock.Mock()
        manager.get_app.return_value = mock.sentinel.selected_app
        manager.verify.return_value = good_claims()
        manager.legacy_client = mock.Mock()
        firebase_module = types.ModuleType("app.core.firebase")
        firebase_module.get_firebase_app = manager.get_app
        firebase_module.get_firestore_client = manager.legacy_client
        admin_module = types.ModuleType("firebase_admin")
        admin_module.auth = types.SimpleNamespace(verify_id_token=manager.verify)
        modules = {"app.core.firebase": firebase_module, "firebase_admin": admin_module}
        return manager, modules

    def test_reuses_selected_app_then_verifies_with_that_app(self):
        manager, modules = self.build_modules()
        with mock.patch.dict(sys.modules, modules):
            user = verify_bearer_token("Bearer " + TOKEN)
        self.assertEqual(user.uid, UID)
        self.assertEqual(
            manager.mock_calls,
            [
                mock.call.get_app(),
                mock.call.verify(TOKEN, app=mock.sentinel.selected_app, check_revoked=False),
            ],
        )

    def test_auth_receives_the_exact_app_from_the_shared_accessor(self):
        manager, modules = self.build_modules()
        with mock.patch.dict(sys.modules, modules):
            verify_bearer_token("Bearer " + TOKEN)
        self.assertIs(manager.verify.call_args.kwargs["app"], mock.sentinel.selected_app)

    def test_verifier_does_not_build_a_firestore_client(self):
        manager, modules = self.build_modules()
        with mock.patch.dict(sys.modules, modules):
            verify_bearer_token("Bearer " + TOKEN)
        manager.legacy_client.assert_not_called()

    def test_check_revoked_default_is_documented_false(self):
        self.assertIs(tokens.CHECK_REVOKED, False)

    def test_check_revoked_setting_is_passed_through(self):
        manager, modules = self.build_modules()
        with mock.patch.dict(sys.modules, modules), mock.patch.object(tokens, "CHECK_REVOKED", True):
            verify_bearer_token("Bearer " + TOKEN)
        manager.verify.assert_called_once_with(
            TOKEN, app=mock.sentinel.selected_app, check_revoked=True
        )

    def test_initialisation_failure_is_unavailable_and_safe(self):
        manager, modules = self.build_modules()
        manager.get_app.side_effect = RuntimeError(SECRET_DETAIL)
        with mock.patch.dict(sys.modules, modules):
            with self.assertLogs(LOGGER, level="WARNING") as logs:
                with self.assertRaises(AuthServiceUnavailableError) as ctx:
                    verify_bearer_token("Bearer " + TOKEN)
        manager.verify.assert_not_called()
        self.assertNotIn(SECRET_DETAIL, str(ctx.exception) + "\n".join(logs.output))
        self.assertIsNone(ctx.exception.__context__)

    def test_missing_firebase_admin_package_is_unavailable(self):
        manager, modules = self.build_modules()
        modules["firebase_admin"] = None  # makes the import raise ImportError
        with mock.patch.dict(sys.modules, modules):
            with self.assertLogs(LOGGER, level="WARNING"):
                with self.assertRaises(AuthServiceUnavailableError):
                    verify_bearer_token("Bearer " + TOKEN)

    def test_sdk_token_errors_map_to_authentication_error(self):
        for error in (
            ExpiredIdTokenError(SECRET_DETAIL),
            RevokedIdTokenError(SECRET_DETAIL),
            InvalidIdTokenError(SECRET_DETAIL),
            ValueError(SECRET_DETAIL),
        ):
            with self.subTest(error=type(error).__name__):
                manager, modules = self.build_modules()
                manager.verify.side_effect = error
                with mock.patch.dict(sys.modules, modules):
                    with self.assertLogs(LOGGER, level="WARNING"):
                        with self.assertRaises(AuthenticationError):
                            verify_bearer_token("Bearer " + TOKEN)

    def test_sdk_certificate_error_maps_to_unavailable(self):
        manager, modules = self.build_modules()
        manager.verify.side_effect = CertificateFetchError(SECRET_DETAIL)
        with mock.patch.dict(sys.modules, modules):
            with self.assertLogs(LOGGER, level="WARNING"):
                with self.assertRaises(AuthServiceUnavailableError):
                    verify_bearer_token("Bearer " + TOKEN)

    def test_default_verifier_not_used_when_header_is_bad(self):
        manager, modules = self.build_modules()
        with mock.patch.dict(sys.modules, modules):
            with self.assertRaises(AuthenticationError):
                verify_bearer_token("Basic abc")
        manager.get_app.assert_not_called()
        manager.verify.assert_not_called()


class BoundaryTests(unittest.TestCase):
    def test_dataclass_is_immutable(self):
        user = AuthenticatedUser(uid=UID, is_anonymous=False, email_verified=True)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            user.uid = "other"
        with self.assertRaises(dataclasses.FrozenInstanceError):
            user.email_verified = False

    def test_no_top_level_firebase_or_web_framework_imports(self):
        tree = ast.parse(inspect.getsource(tokens))
        top_level = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_level.add(node.module)
        for name in top_level:
            with self.subTest(module=name):
                self.assertFalse(name.startswith(("firebase", "google", "fastapi", "starlette")))
                self.assertNotEqual(name, "app.core.firebase")

    def test_module_never_initialises_firebase_itself(self):
        source = inspect.getsource(tokens)
        self.assertNotIn("initialize_app", source)
        self.assertNotIn("service_account", source)

    def test_max_token_length_constant(self):
        self.assertEqual(MAX_TOKEN_LENGTH, 4096)


if __name__ == "__main__":
    unittest.main()
