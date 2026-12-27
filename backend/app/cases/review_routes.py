"""HTTP routes for Phase 3B. Importing this module does not touch Firebase."""

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.authorization import require_verified_email
from app.auth.reviewer import require_reviewer
from app.auth.tokens import AuthenticatedUser
from app.cases.review import (
    DecisionRequest,
    PatientFollowupRequest,
    ReviewConflict,
    ReviewNotFound,
    ReviewStore,
    ReviewUnavailable,
)
from app.cases.routes import _SafeCaseRoute, _verified_development_firestore_client, get_case_config
from app.cases.service import CONSENT_COPY_VERSION, CaseServiceConfig
from app.core.project_guard import verify_development_project

reviewer_router = APIRouter(prefix="/api/v1/reviewer", tags=["reviewer"], route_class=_SafeCaseRoute)
case_review_router = APIRouter(prefix="/api/v1/cases", tags=["case-review"], route_class=_SafeCaseRoute)
consent_router = APIRouter(prefix="/api/v1/case-consent", tags=["consent"])


def get_review_store(config: CaseServiceConfig = Depends(get_case_config)) -> ReviewStore:
    if not config.can_read:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Case service is unavailable.")
    return ReviewStore(_verified_development_firestore_client, verify_development_project)


def _run(func: Callable[[], Any]) -> Any:
    try:
        return func()
    except ReviewNotFound as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    except ReviewConflict as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except ReviewUnavailable as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from None


@consent_router.get("")
def consent_notice(config: CaseServiceConfig = Depends(get_case_config)) -> dict:
    accepting = config.can_create and config.consent_version == CONSENT_COPY_VERSION
    if not accepting:
        return {"accepting_cases": False, "version": None, "retention_days": None, "wording": None}
    days = config.retention_days
    return {
        "accepting_cases": True,
        "version": config.consent_version,
        "retention_days": days,
        "wording": {
            "en": (
                f"I agree that M-CPA may store the question I submit and share it with the authorised "
                f"human reviewer so they can review and respond. The case and related review "
                f"records will be retained for up to {days} days from submission. After that, "
                f"they become eligible for deletion under the approved retention process; "
                f"deletion may occur after a short operational delay. Do not include names, "
                f"phone numbers, addresses, hospital numbers, or other direct identifiers. "
                f"I can withdraw consent "
                f"at any time; withdrawal stops further review. This service is not for "
                f"emergencies. Do not wait for a reviewer if you may need urgent care."
            ),
            "ha": (
                f"Na amince M-CPA ya adana tambayar da na aika kuma ya ba mai dubawa mai izini damar "
                f"karanta ta da ba da amsa. Za a ajiye buƙatar da bayanan da suka shafe ta har "
                f"zuwa kwanaki {days} daga ranar aika ta. Bayan haka za su cancanci gogewa bisa "
                f"tsarin ajiyar bayanai da aka amince da shi; ana iya samun ɗan jinkiri kafin a "
                f"kammala gogewar. Kada ka saka sunaye, lambobin waya, adireshi, lambobin asibiti ko wasu bayanan da za su iya gane mutum. Zan iya janye amincewata a kowane lokaci; janyewar za ta "
                f"dakatar da ƙarin dubawa. Wannan sabis ba na gaggawa ba ne. Kada ka jira mai "
                f"dubawa idan kana buƙatar taimakon gaggawa."
            ),
        },
    }


@reviewer_router.get("/me")
def me(user: AuthenticatedUser = Depends(require_reviewer)) -> dict:
    return {"reviewer": True}


@reviewer_router.get("/cases")
def queue(
    user: AuthenticatedUser = Depends(require_reviewer),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(store.queue)


@reviewer_router.get("/cases/{case_id}")
def view_case(
    case_id: str,
    user: AuthenticatedUser = Depends(require_reviewer),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.view(case_id, user.uid))


@reviewer_router.post("/cases/{case_id}/assignment")
def assign(
    case_id: str,
    user: AuthenticatedUser = Depends(require_reviewer),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.assign(case_id, user.uid))


@reviewer_router.post("/cases/{case_id}/decisions")
def decide(
    case_id: str,
    body: DecisionRequest,
    user: AuthenticatedUser = Depends(require_reviewer),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.decide(case_id, user.uid, body))


@reviewer_router.get("/cases/{case_id}/audit")
def audit(
    case_id: str,
    user: AuthenticatedUser = Depends(require_reviewer),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.audit_history(case_id))


@case_review_router.get("/{case_id}/review")
def followup(
    case_id: str,
    user: AuthenticatedUser = Depends(require_verified_email),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.followup(case_id, user.uid))


@case_review_router.post("/{case_id}/followup")
def patient_followup(
    case_id: str,
    body: PatientFollowupRequest,
    user: AuthenticatedUser = Depends(require_verified_email),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.submit_patient_followup(case_id, user.uid, body))


@case_review_router.post("/{case_id}/consent/withdraw")
def withdraw(
    case_id: str,
    user: AuthenticatedUser = Depends(require_verified_email),
    store: ReviewStore = Depends(get_review_store),
) -> Any:
    return _run(lambda: store.withdraw(case_id, user.uid))
