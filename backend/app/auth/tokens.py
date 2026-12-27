"""Firebase ID-token verification core for M-CPA Phase 3A (Stage 1).

No FastAPI, no routes, no Firestore access. Turns an Authorization header
into a minimal AuthenticatedUser, or raises a fixed-message error.

Rules:
  * The UID comes ONLY from successfully verified Firebase claims. A UID sent
    by a client is never an input here.
  * Firebase Admin is reused through the project's existing initialisation
    (app.core.firebase.get_firestore_client). This module never sets up
    Firebase itself and has no top-level Firebase imports.
  * Errors have fixed messages and no exception chain. Tokens, UIDs, claims
    and SDK messages are never placed in errors or logs. Logs contain only
    the exception class name.
  * Missing or invalid provider information is treated as NOT registered.
    Only the exact boolean True counts as a verified email.
  * No email address or other personal claim is returned.

Trade-off, check_revoked=False: no extra network call per request, but a
token for an account disabled or deleted after issue stays valid until it
expires (up to about an hour). Revocation checking can be enabled later for
sensitive operations such as case creation.

This module does not authorise anyone. Guest, registered and verified-email
rules are applied by later layers using the returned flags.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

MAX_TOKEN_LENGTH = 4096
UID_MAX_LENGTH = 128  # Firebase UIDs are at most 128 characters.
CHECK_REVOKED = False  # See the trade-off in the module docstring.
ANONYMOUS_PROVIDER = "anonymous"

# "Bearer" (any case), exactly one space, then printable ASCII with no spaces.
_BEARER_RE = re.compile(r"[Bb][Ee][Aa][Rr][Ee][Rr] ([\x21-\x7e]+)")
_MAX_HEADER_LENGTH = len("Bearer ") + MAX_TOKEN_LENGTH

# Matched by class name (including parent classes) so this module needs no
# Firebase imports and works across SDK versions.
_INVALID_TOKEN_ERRORS = frozenset(
    {
        "InvalidIdTokenError",
        "ExpiredIdTokenError",
        "RevokedIdTokenError",
        "UserDisabledError",
        "ValueError",
    }
)
_UNAVAILABLE_ERRORS = frozenset(
    {
        "CertificateFetchError",
        "TransportError",
        "ConnectionError",
        "TimeoutError",
        "Timeout",
    }
)
_UNAVAILABLE_CODES = frozenset({"UNAVAILABLE", "DEADLINE_EXCEEDED"})


class AuthenticationError(Exception):
    """Missing, malformed, invalid, expired or revoked credentials."""

    def __init__(self) -> None:
        super().__init__("Authentication failed.")


class AuthServiceUnavailableError(Exception):
    """Firebase authentication could not be reached or set up."""

    def __init__(self) -> None:
        super().__init__("Authentication service unavailable.")


@dataclass(frozen=True)
class AuthenticatedUser:
    """Minimal verified identity. Deliberately has no email or name.

    is_anonymous is True for anonymous accounts AND whenever the provider
    claim is missing or unusable (fail closed). Read it as "not a registered
    account".
    """

    uid: str
    is_anonymous: bool
    email_verified: bool


def extract_bearer_token(authorization_header: Any) -> str:
    """Return the token from 'Bearer <token>' or raise AuthenticationError."""
    if (
        not isinstance(authorization_header, str)
        or len(authorization_header) > _MAX_HEADER_LENGTH
    ):
        raise AuthenticationError()
    match = _BEARER_RE.fullmatch(authorization_header)
    if match is None:
        raise AuthenticationError()
    token = match.group(1)
    if len(token) > MAX_TOKEN_LENGTH:
        raise AuthenticationError()
    return token


def _is_valid_uid(value: Any) -> bool:
    if not isinstance(value, str) or not 0 < len(value) <= UID_MAX_LENGTH:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:  # e.g. lone surrogate characters
        return False
    return True


def _classify_failure(exc: Exception) -> str:
    """Return 'invalid' or 'unavailable'. Unknown errors fail closed as invalid."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & _INVALID_TOKEN_ERRORS:
        return "invalid"
    code = getattr(exc, "code", None)
    if names & _UNAVAILABLE_ERRORS or (
        isinstance(code, str) and code in _UNAVAILABLE_CODES
    ):
        return "unavailable"
    return "invalid"


def _firebase_admin_verifier(token: str) -> Any:
    """Default verifier: selected named Firebase Admin app + Admin Auth verification."""
    failed = False
    app = None
    try:
        # Lazy imports keep Firebase out of isolated tests. The app comes from the
        # shared accessor, so Auth and Firestore always use the same selected app.
        from app.core.firebase import get_firebase_app
        from firebase_admin import auth

        app = get_firebase_app()
    except Exception as exc:  # noqa: BLE001 - reported generically below
        logger.warning(
            "Firebase Admin unavailable for token verification (%s).",
            type(exc).__name__,
        )
        failed = True
    if failed:
        raise AuthServiceUnavailableError()
    return auth.verify_id_token(token, app=app, check_revoked=CHECK_REVOKED)


def _user_from_claims(claims: Any) -> AuthenticatedUser:
    if not isinstance(claims, dict):
        raise AuthenticationError()

    uid = claims.get("uid")
    if not _is_valid_uid(uid):
        raise AuthenticationError()
    if "sub" in claims and claims["sub"] != uid:
        raise AuthenticationError()

    firebase_claim = claims.get("firebase")
    provider = (
        firebase_claim.get("sign_in_provider")
        if isinstance(firebase_claim, dict)
        else None
    )
    registered = (
        isinstance(provider, str)
        and provider != ""
        and provider != ANONYMOUS_PROVIDER
    )

    return AuthenticatedUser(
        uid=uid,
        is_anonymous=not registered,
        email_verified=claims.get("email_verified") is True,
    )


def verify_bearer_token(
    authorization_header: Any,
    verifier: Optional[Callable[[str], Any]] = None,
) -> AuthenticatedUser:
    """Verify an Authorization header and return the verified identity.

    Raises:
        AuthenticationError: header or token missing, malformed or not valid.
        AuthServiceUnavailableError: Firebase could not be reached or set up.

    The verifier is never called for a malformed header.
    """
    token = extract_bearer_token(authorization_header)
    verify = verifier if verifier is not None else _firebase_admin_verifier

    outcome = None
    claims = None
    try:
        claims = verify(token)
    except AuthServiceUnavailableError:
        outcome = "unavailable"
    except Exception as exc:  # noqa: BLE001 - classified, never re-raised
        outcome = _classify_failure(exc)
        logger.warning(
            "Token verification failed (%s, %s).", outcome, type(exc).__name__
        )

    # Raised outside the except block so no exception chain is attached.
    if outcome == "unavailable":
        raise AuthServiceUnavailableError()
    if outcome is not None:
        raise AuthenticationError()
    return _user_from_claims(claims)
