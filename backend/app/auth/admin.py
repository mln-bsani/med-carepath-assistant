"""Administrator authorization (Stage 3A). Fails closed.

Requires a valid, unrevoked Firebase token, a registered account, a verified
email and a UID equal to the server-side MCPA_ADMIN_UID. Independent of the
reviewer grant: MCPA_REVIEWER_UID is never read here.

    401  missing, invalid, expired or revoked credentials
    403  authenticated, but not the administrator
    503  authentication or admin configuration cannot be evaluated
"""

import hmac
import logging
import os
from typing import Any, Callable, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials

from app.auth.dependencies import bearer_scheme
from app.auth.reviewer import _verify_with_revocation
from app.auth.tokens import (
    AuthenticatedUser,
    AuthenticationError,
    AuthServiceUnavailableError,
    verify_bearer_token,
)

logger = logging.getLogger(__name__)

ENV_ADMIN_UID = "MCPA_ADMIN_UID"
DENIED_DETAIL = "Admin access denied."
UNCONFIGURED_DETAIL = "Admin access is unavailable."


def get_admin_verifier() -> Callable[[str], Any]:
    """Token verifier with revocation checking. Overridable in tests."""
    return _verify_with_revocation


def _configured_admin_uid() -> Optional[str]:
    value = os.environ.get(ENV_ADMIN_UID, "")
    if not 0 < len(value) <= 128 or not value.isascii():
        return None
    if any(c.isspace() or not c.isprintable() for c in value):
        return None
    return value


def require_admin(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    verifier: Callable[[str], Any] = Depends(get_admin_verifier),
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

    # Checked after authentication so anonymous callers learn nothing about setup.
    expected = _configured_admin_uid()
    if expected is None:
        logger.warning("Admin access refused: %s is missing or invalid.", ENV_ADMIN_UID)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNCONFIGURED_DETAIL)
    if (
        user.is_anonymous is not False
        or user.email_verified is not True
        or not hmac.compare_digest(user.uid.encode("utf-8"), expected.encode("utf-8"))
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, DENIED_DETAIL)
    return user
