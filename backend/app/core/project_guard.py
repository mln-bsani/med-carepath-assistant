"""Firebase project isolation guard for M-CPA case data.

Reuses an already-built Firestore client (from the existing
get_firestore_client()). Creates no Firebase app and imports no Firebase.

Fails closed unless ALL of these hold:
  * MCPA_CASE_ENVIRONMENT is exactly "development"
  * MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID is set (not blank)
  * the client's real project ID is a non-empty string
  * the two project IDs are exactly equal

Nothing is cached: it is called before every case read, write or cleanup.
Errors are fixed text and never contain a project ID.
"""

import os
from typing import Any, Mapping, Optional

ENV_ENVIRONMENT = "MCPA_CASE_ENVIRONMENT"
ENV_ALLOWED_PROJECT = "MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID"


class ProjectIsolationError(Exception):
    def __init__(self) -> None:
        super().__init__("Firebase project check failed.")


def verify_development_project(
    client: Any, environ: Optional[Mapping[str, str]] = None
) -> None:
    env = os.environ if environ is None else environ
    ok = False
    try:
        environment = env.get(ENV_ENVIRONMENT)
        allowed = env.get(ENV_ALLOWED_PROJECT)
        actual = getattr(client, "project", None)
        ok = (
            environment == "development"
            and isinstance(allowed, str)
            and allowed.strip() != ""
            and isinstance(actual, str)
            and actual.strip() != ""
            and actual == allowed.strip()
        )
    except Exception:  # noqa: BLE001 - any doubt means closed
        ok = False
    if not ok:
        raise ProjectIsolationError()
