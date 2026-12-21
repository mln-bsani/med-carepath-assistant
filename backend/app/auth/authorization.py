"""Authorization gates for M-CPA Phase 3A (Stage 3).

Two FastAPI dependencies layered on top of get_current_user:

    get_current_user -> require_registered_user -> require_verified_email

Because each gate depends on the one before it, an anonymous user is always
rejected at the registration gate, before the email check is reached.

Error bodies are fixed strings. They never include a UID, an email address
or any token detail. Missing or invalid credentials (401) and service
outages (503) are handled by get_current_user and are not changed here.

No Firestore access, no logging, no reviewer logic. These gates are not
attached to any route yet.
"""

from fastapi import Depends, HTTPException, status

from app.auth.dependencies import get_current_user
from app.auth.tokens import AuthenticatedUser

REGISTERED_REQUIRED_DETAIL = "Registered account required."
VERIFIED_EMAIL_REQUIRED_DETAIL = "Verified email required."


def require_registered_user(
    user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """Allow only registered (non-anonymous) users. Fails closed."""
    if user.is_anonymous is not False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=REGISTERED_REQUIRED_DETAIL,
        )
    return user


def require_verified_email(
    user: AuthenticatedUser = Depends(require_registered_user),
) -> AuthenticatedUser:
    """Allow only registered users whose email is verified. Fails closed."""
    if user.email_verified is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=VERIFIED_EMAIL_REQUIRED_DETAIL,
        )
    return user
