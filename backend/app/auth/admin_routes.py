"""Admin HTTP routes (Stage 3A). Importing this module does not touch Firebase.

The dependency is on the router, so every route added here is protected.
"""

from fastapi import APIRouter, Depends, Response

from app.auth.admin import require_admin

admin_router = APIRouter(
    prefix="/api/v1/admin", tags=["admin"], dependencies=[Depends(require_admin)]
)


@admin_router.get("/me")
def admin_me(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"admin": True}
