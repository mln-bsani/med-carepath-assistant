"""Protected case routes for M-CPA Phase 3A (Stage 4.2).

    POST /api/v1/cases              create (verified email required)
    GET  /api/v1/cases/{case_id}    one of the caller's cases
    GET  /api/v1/cases              the caller's cases

Auth is attached per route with the existing dependencies. There is no
router-level default and no global middleware, so public routes such as
/api/v1/ai/query are unaffected.

Importing this module never touches Firebase or Firestore. The repository
is built on first use, and the emergency detector is imported lazily.

Validation errors on these routes return a fixed body, so submitted
question text is never echoed. This is local to this router.
"""

import os
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.auth.authorization import require_verified_email
from app.auth.tokens import AuthenticatedUser
from app.cases.repository import FirestoreCaseRepository
from app.cases.schemas import CaseCreateRequest, CaseResponse
from app.cases.security import CaseNotFoundError
from app.cases.service import (
    CaseConflictError,
    CaseConsentVersionMismatchError,
    CaseService,
    CaseServiceConfig,
    CaseServiceUnavailableError,
    default_emergency_detector,
    load_config_from_env,
)

INVALID_REQUEST_DETAIL = "Invalid request."
NOT_FOUND_DETAIL = "Case not found."
CONFLICT_DETAIL = "Case already exists."
UNAVAILABLE_DETAIL = "Case service is unavailable."


class _SafeCaseRoute(APIRoute):
    """Replaces FastAPI's 422 body (which echoes input) for these routes only."""

    def get_route_handler(self) -> Callable[[Request], Any]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    content={"detail": INVALID_REQUEST_DETAIL},
                )

        return handler


router = APIRouter(prefix="/api/v1/cases", tags=["cases"], route_class=_SafeCaseRoute)

_repository = None
_repository_project = None
ENV_CASE_ENVIRONMENT = "MCPA_CASE_ENVIRONMENT"
ENV_ALLOWED_FIREBASE_PROJECT = "MCPA_CASE_ALLOWED_FIREBASE_PROJECT_ID"


def _verified_development_firestore_client() -> Any:
    """Fail closed unless the existing Firebase client is the allowlisted dev project."""
    if os.environ.get(ENV_CASE_ENVIRONMENT, "").strip().lower() != "development":
        raise RuntimeError("Case storage is not configured for development.")
    allowed_project = os.environ.get(ENV_ALLOWED_FIREBASE_PROJECT, "").strip()
    if not allowed_project:
        raise RuntimeError("Development Firebase project is not allowlisted.")
    from app.core.firebase import get_firestore_client

    client = get_firestore_client()
    actual_project = getattr(client, "project", None)
    if not isinstance(actual_project, str) or not actual_project or actual_project != allowed_project:
        raise RuntimeError("Firebase project does not match the development allowlist.")
    return client


def get_case_repository() -> FirestoreCaseRepository:
    """Lazy singleton; only the explicitly allowlisted development project is accepted."""
    global _repository, _repository_project
    try:
        client = _verified_development_firestore_client()
        project = client.project
        if _repository is not None and _repository_project != project:
            raise RuntimeError("Cached case repository project mismatch.")
        if _repository is None:
            _repository = FirestoreCaseRepository()
            _repository_project = project
        return _repository
    except Exception:
        # Never expose Firebase details or project identifiers to API callers.
        raise _unavailable() from None


def get_case_config() -> CaseServiceConfig:
    return load_config_from_env()


def get_emergency_detector() -> Callable[[str], bool]:
    return default_emergency_detector


def get_case_service(
    repository: Any = Depends(get_case_repository),
    config: CaseServiceConfig = Depends(get_case_config),
    detector: Callable[[str], bool] = Depends(get_emergency_detector),
) -> CaseService:
    return CaseService(
        repository, config_provider=lambda: config, emergency_detector=detector
    )


def _unavailable() -> HTTPException:
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE_DETAIL)


@router.post("", response_model=CaseResponse, status_code=status.HTTP_201_CREATED)
def create_case(
    body: CaseCreateRequest,
    user: AuthenticatedUser = Depends(require_verified_email),
    service: CaseService = Depends(get_case_service),
) -> Any:
    outcome = None
    try:
        return service.create_case(body, user)
    except CaseConflictError:
        outcome = "conflict"
    except CaseConsentVersionMismatchError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Consent notice changed. Review the current notice and try again.") from None
    except CaseServiceUnavailableError:
        outcome = "unavailable"
    if outcome == "conflict":
        raise HTTPException(status.HTTP_409_CONFLICT, CONFLICT_DETAIL)
    raise _unavailable()


@router.get("/{case_id}", response_model=CaseResponse)
def get_case(
    case_id: str,
    user: AuthenticatedUser = Depends(require_verified_email),
    service: CaseService = Depends(get_case_service),
) -> Any:
    outcome = None
    try:
        return service.get_case(case_id, user)
    except CaseNotFoundError:
        outcome = "not_found"
    except (CaseServiceUnavailableError, CaseConflictError):
        outcome = "unavailable"
    if outcome == "not_found":
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    raise _unavailable()


@router.get("", response_model=list[CaseResponse])
def list_cases(
    user: AuthenticatedUser = Depends(require_verified_email),
    service: CaseService = Depends(get_case_service),
) -> Any:
    outcome = None
    try:
        return service.list_cases(user)
    except CaseNotFoundError:
        outcome = "not_found"
    except (CaseServiceUnavailableError, CaseConflictError):
        outcome = "unavailable"
    if outcome == "not_found":
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    raise _unavailable()
