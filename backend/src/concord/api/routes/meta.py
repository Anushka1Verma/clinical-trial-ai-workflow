from fastapi import APIRouter
from sqlalchemy import text

from concord.api.deps import DB, CurrentUser
from concord.schemas import UserOut

router = APIRouter(tags=["meta"])


@router.get("/health")
def health(db: DB) -> dict[str, str]:
    """Liveness check; also confirms the database answers."""
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    """The signed-in user (the dev stand-in for now)."""
    return UserOut.model_validate(user)
