import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.auth.dependencies import get_current_user
from app.auth.tokens import (
    AuthenticatedUser,
    AuthenticationError,
    AuthServiceUnavailableError,
)


class GetCurrentUserTests(unittest.TestCase):
    def setUp(self):
        self.credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials="test-token",
        )
        self.user = AuthenticatedUser(
            uid="verified-test-uid",
            is_anonymous=False,
            email_verified=True,
        )

    def test_valid_token_returns_authenticated_user(self):
        with patch(
            "app.auth.dependencies.verify_bearer_token",
            return_value=self.user,
        ) as verifier:
            result = get_current_user(self.credentials)

        self.assertIs(result, self.user)
        verifier.assert_called_once_with("Bearer test-token")

    def test_missing_credentials_returns_401(self):
        with patch("app.auth.dependencies.verify_bearer_token") as verifier:
            with self.assertRaises(HTTPException) as ctx:
                get_current_user(None)

        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.detail, "Authentication required.")
        self.assertEqual(
            ctx.exception.headers.get("WWW-Authenticate"),
            "Bearer",
        )
        verifier.assert_not_called()

    def test_invalid_token_returns_401(self):
        with patch(
            "app.auth.dependencies.verify_bearer_token",
            side_effect=AuthenticationError(),
        ):
            with self.assertRaises(HTTPException) as ctx:
                get_current_user(self.credentials)

        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.detail, "Authentication failed.")
        self.assertEqual(
            ctx.exception.headers.get("WWW-Authenticate"),
            "Bearer",
        )

    def test_auth_service_unavailable_returns_503(self):
        with patch(
            "app.auth.dependencies.verify_bearer_token",
            side_effect=AuthServiceUnavailableError(),
        ):
            with self.assertRaises(HTTPException) as ctx:
                get_current_user(self.credentials)

        self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(
            ctx.exception.detail,
            "Authentication service unavailable.",
        )

    def test_token_error_details_are_not_exposed(self):
        secret_detail = "private-token-or-sdk-detail"
        with patch(
            "app.auth.dependencies.verify_bearer_token",
            side_effect=AuthenticationError(),
        ):
            with self.assertRaises(HTTPException) as ctx:
                get_current_user(self.credentials)

        self.assertNotIn(secret_detail, str(ctx.exception.detail))


if __name__ == "__main__":
    unittest.main()
