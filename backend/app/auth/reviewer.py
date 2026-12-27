"""Single-reviewer authorization (Phase 3B). Fails closed.

Requires: valid token, not revoked, registered, verified email, and a UID equal
to the server-side MCPA_REVIEWER_UID. Client-supplied roles are never read.
"""

import hmac
import os
from typing import Any, Callable, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials

from app.auth.dependencies import bearer_scheme
from app.auth.tokens import (
    AuthenticatedUser,
    AuthenticationError,
    AuthServiceUnavailableError,
    verify_bearer_token,
)

ENV_REVIEWER_UID = "MCPA_REVIEWER_UID"
DENIED_DETAIL = "Reviewer access denied."


def _verify_with_revocation(token: str) -> Any:
    try:
        from app.core.firebase import get_firebase_app
        from firebase_admin import auth

        app = get_firebase_app()
    except Exception:
        raise AuthServiceUnavailableError() from None
    return auth.verify_id_token(token, app=app, check_revoked=True)


def get_revocation_verifier() -> Callable[[str], Any]:
    return _verify_with_revocation


def _configured_reviewer_uid() -> Optional[str]:
    value = os.environ.get(ENV_REVIEWER_UID, "")
    if not 0 < len(value) <= 128 or not value.isascii():
        return None
    if any(c.isspace() or not c.isprintable() for c in value):
        return None
    return value


def require_reviewer(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    verifier: Callable[[str], Any] = Depends(get_revocation_verifier),
) -> AuthenticatedUser:
    challenge = {"WWW-Authenticate": "Bearer"}
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentication required.", challenge)
    try:
        user = verify_bearer_token(
            f"{credentials.scheme} {credentials.credentials}", verifier=verifier
        )
    except AuthenticationError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Authentication failed.", challenge
        ) from None
    except AuthServiceUnavailableError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Authentication service unavailable."
        ) from None

    expected = _configured_reviewer_uid()
    if (
        expected is None
        or user.is_anonymous is not False
        or user.email_verified is not True
        or not hmac.compare_digest(user.uid.encode("utf-8"), expected.encode("utf-8"))
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, DENIED_DETAIL)
    return user
