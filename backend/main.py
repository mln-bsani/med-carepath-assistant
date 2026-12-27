import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.ai.schemas import QuestionRequest, CPAResponse
from app.ai.service import process_question
from app.core.firebase import get_firebase_app


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Initialize optional vector services during application startup.
    Firestore remains independent of vector initialization.
    """

    app.state.vector_search_ready = False

    selected_environment = os.getenv("MCPA_FIREBASE_ENVIRONMENT")
    expected_projects = {
        "development": "m-cpa-development",
        "production": "med-carepath-assistant",
    }
    expected_project = expected_projects.get(selected_environment)

    if expected_project is None:
        raise RuntimeError("M-CPA Firebase environment is not configured.")

    firebase_app = get_firebase_app()

    if firebase_app.project_id != expected_project:
        raise RuntimeError("M-CPA Firebase project validation failed.")


    try:
        from app.vector.init import initialize_vector_services

        initialize_vector_services()
        app.state.vector_search_ready = True

    except Exception as error:
        print(
            "M-CPA VECTOR INITIALIZATION FAILED:",
            type(error).__name__,
            str(error)[:300],
        )
        print(
            "Firestore service remains available."
        )

    yield


app = FastAPI(
    title="Med CarePath Assistant API",
    description=(
        "Backend API for healthcare navigation, laboratory workflow, "
        "and verified healthcare information assistance."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Phase 3A: protected case routes (verified email required per route).
# Public routes such as /api/v1/ai/query are unchanged and stay public.
from app.cases.routes import router as cases_router  # noqa: E402
from app.cases.review_routes import case_review_router, consent_router, reviewer_router
from app.auth.admin_routes import admin_router  # noqa: E402

app.include_router(cases_router)
app.include_router(reviewer_router)
app.include_router(case_review_router)
app.include_router(consent_router)
# Stage 3A: admin routes only. Public routes are unaffected.
app.include_router(admin_router)


@app.get("/")
async def root():
    return {
        "message": "Med CarePath Assistant API is running"
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "M-CPA API",
        "version": "0.1.0",
        "vector_search": (
            "ready"
            if app.state.vector_search_ready
            else "unavailable"
        ),
    }


@app.post(
    "/api/v1/ai/query",
    response_model=CPAResponse,
)
async def query_ai(request: QuestionRequest) -> CPAResponse:
    """
    Main M-CPA query endpoint.
    Current question processing remains on Phase 1 Firestore.
    """

    return await process_question(request)
