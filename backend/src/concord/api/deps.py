from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from concord.config import get_settings
from concord.db import get_session
from concord.errors import NotFound
from concord.models import User, Workflow

DB = Annotated[Session, Depends(get_session)]


def get_current_user(db: DB) -> User:
    """Development stand-in: everyone is the configured dev user.

    Replace with real sign-in (OIDC token validation, e.g. Keycloak) before any real data.
    """
    s = get_settings()
    user = db.scalar(select(User).where(User.email == s.dev_user_email))
    if user is None:
        user = User(email=s.dev_user_email, name=s.dev_user_name)
        db.add(user)
        db.commit()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def load_workflow(db: Session, workflow_id: int) -> Workflow:
    """Load a workflow by id.

    Args:
        db: Open session.
        workflow_id: The id from the URL.

    Returns:
        The workflow.

    Raises:
        NotFound: No such workflow (404).
    """
    wf = db.get(Workflow, workflow_id)
    if wf is None:
        raise NotFound(f"Workflow {workflow_id} not found.")
    return wf
