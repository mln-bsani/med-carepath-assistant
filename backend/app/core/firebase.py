"""Selected-environment Firebase Admin access for M-CPA.

MCPA_FIREBASE_ENVIRONMENT must be exactly "development" or "production".
Each environment has a fixed project ID and its own NAMED Firebase Admin app:

    development  m-cpa-development       app "mcpa-development"
                 credentials: Application Default Credentials, accepted ONLY if
                 they are impersonated credentials whose target principal is
                 DEV_SERVICE_ACCOUNT. FIREBASE_SERVICE_ACCOUNT_JSON is never read.
    production   med-carepath-assistant  app "mcpa-production"
                 credentials: FIREBASE_SERVICE_ACCOUNT_JSON, whose project_id
                 must equal the production project exactly.

There is no default app, no fallback between environments and no arbitrary
project IDs. Everything fails closed with fixed messages. Credential values,
parse errors and SDK messages are never placed in errors or logs (only the
exception class name is logged).

LIMITS OF THE DEVELOPMENT IDENTITY CHECK
  * options={"projectId": ...} and Firestore client.project are NOT identity
    proof: the client project is simply the app's projectId option.
  * The impersonation target comes from local ADC metadata. The tokens minted
    are for that principal, but this is not an online proof of what Google
    issues, and delegation chains are not inspected.
  * What the service account may access is enforced only by IAM. Keep its
    roles limited to the development project.
"""

import json
import logging
import os
import threading
from types import MappingProxyType

import firebase_admin
from firebase_admin import credentials, firestore
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

ENV_SELECTOR = "MCPA_FIREBASE_ENVIRONMENT"
SERVICE_ACCOUNT_ENV = "FIREBASE_SERVICE_ACCOUNT_JSON"
DEV_PROJECT_ID = "m-cpa-development"
PROD_PROJECT_ID = "med-carepath-assistant"
DEV_SERVICE_ACCOUNT = "mcpa-development-backend@m-cpa-development.iam.gserviceaccount.com"
ADC_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)

_ENVIRONMENTS = MappingProxyType(
    {
        "development": MappingProxyType(
            {"project_id": DEV_PROJECT_ID, "app_name": "mcpa-development"}
        ),
        "production": MappingProxyType(
            {"project_id": PROD_PROJECT_ID, "app_name": "mcpa-production"}
        ),
    }
)

_MSG_GENERIC = "Firebase configuration is invalid."
_MSG_MISSING_JSON = "FIREBASE_SERVICE_ACCOUNT_JSON ba ya cikin .env fayil!"
_LOCK = threading.RLock()
# An existing named app is trusted only if this module created it after
# validating the selected environment's credentials in this process.
# A same-project app created elsewhere is not proof of credential identity.
_OWNED_APPS = {}


class FirebaseConfigurationError(ValueError):
    """Fixed-message configuration or credential failure. Never carries details."""

    def __init__(self, message: str = _MSG_GENERIC) -> None:
        super().__init__(
            message if message in (_MSG_GENERIC, _MSG_MISSING_JSON) else _MSG_GENERIC
        )


class _VerifiedAdcCredential(credentials.Base):
    """Wraps ADC that has ALREADY passed the identity check."""

    def __init__(self, google_credentials):
        self._google_credentials = google_credentials

    def get_credential(self):
        return self._google_credentials


def _selected_environment() -> str:
    value = os.getenv(ENV_SELECTOR)
    if not isinstance(value, str) or value not in _ENVIRONMENTS:
        raise FirebaseConfigurationError()
    return value


def _load_adc():
    """Return (google_credentials, impersonation_target_or_None). Local only."""
    import google.auth
    from google.auth import impersonated_credentials

    creds, _project = google.auth.default(scopes=list(ADC_SCOPES))
    if not isinstance(creds, impersonated_credentials.Credentials):
        return creds, None
    principal = getattr(creds, "service_account_email", None)
    if not isinstance(principal, str):
        principal = getattr(creds, "signer_email", None)
    return creds, principal if isinstance(principal, str) else None


def _build_credential(environment: str):
    if environment == "development":
        # Production JSON is deliberately never read on this path.
        creds, principal = _load_adc()
        if principal != DEV_SERVICE_ACCOUNT:
            raise FirebaseConfigurationError()
        return _VerifiedAdcCredential(creds)

    raw = os.getenv(SERVICE_ACCOUNT_ENV)
    if not raw:
        raise FirebaseConfigurationError(_MSG_MISSING_JSON)
    # Karanta gaba ɗayan JSON ɗin daga .env
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or parsed.get("project_id") != PROD_PROJECT_ID:
        raise FirebaseConfigurationError()
    return credentials.Certificate(parsed)


def _resolve():
    spec = _ENVIRONMENTS[_selected_environment()]
    name, project = spec["app_name"], spec["project_id"]
    environment = "development" if project == DEV_PROJECT_ID else "production"
    try:
        app = firebase_admin.get_app(name)
    except ValueError:
        app = None

    if app is not None:
        # Project ID alone is not credential identity. Only reuse an app whose
        # object identity was registered immediately after this module created
        # it from the validated credentials for this exact environment.
        if _OWNED_APPS.get(name) is not app:
            raise FirebaseConfigurationError()
    else:
        credential = _build_credential(environment)
        try:
            app = firebase_admin.initialize_app(
                credential, options={"projectId": project}, name=name
            )
        except ValueError:
            # Another initializer created this name. Its credential identity is
            # unknown, so fail closed rather than adopting the foreign app.
            app = None
        if app is None:
            raise FirebaseConfigurationError()
        _OWNED_APPS[name] = app

    if getattr(app, "project_id", None) != project:
        raise FirebaseConfigurationError()
    return app, project


def _guarded(operation):
    failure = None
    result = None
    with _LOCK:
        try:
            result = operation()
        except FirebaseConfigurationError as exc:
            failure = exc
        except Exception as exc:  # noqa: BLE001 - replaced by a fixed error
            logger.warning("Firebase setup failed (%s).", type(exc).__name__)
            failure = FirebaseConfigurationError()
    if failure is not None:
        raise failure  # raised outside the except block: no exception chain
    return result


def get_firebase_app():
    """Return the selected, validated, named Firebase Admin app."""
    return _guarded(_resolve)[0]


def _client():
    app, project = _resolve()
    client = firestore.client(app=app)
    if getattr(client, "project", None) != project:
        raise FirebaseConfigurationError()
    return client


def get_firestore_client():
    """Firestore client bound to the selected named app (public interface unchanged)."""
    return _guarded(_client)
