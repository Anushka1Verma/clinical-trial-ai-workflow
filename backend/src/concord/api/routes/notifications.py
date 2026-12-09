import time
from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update

from concord import db as database
from concord.api.deps import DB, CurrentUser
from concord.config import get_settings
from concord.models import Notification, utcnow
from concord.schemas import MarkRead, NotificationOut

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
def list_notifications(
    db: DB, user: CurrentUser, unread_only: bool = False, limit: int = 50
) -> list[Notification]:
    """The current user's notifications, newest first.

    Args:
        unread_only: Only those not marked read.
        limit: At most this many.
    """
    q = (
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.id.desc())
        .limit(min(limit, 200))
    )
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    return list(db.scalars(q))


@router.post("/read", status_code=204)
def mark_read(body: MarkRead, db: DB, user: CurrentUser) -> None:
    """Mark notifications as read: the given ids, or all when `ids` is omitted."""
    q = update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if body.ids is not None:
        q = q.where(Notification.id.in_(body.ids))
    db.execute(q.values(read_at=utcnow()))
    db.commit()


@router.get("/stream")
def stream(user: CurrentUser, after_id: int = 0) -> StreamingResponse:
    """Server-Sent Events: pushes each new notification to the browser as it is created.

    Browser: new EventSource('/api/v1/notifications/stream?after_id=<last id seen>')
    """
    user_id = user.id
    poll = get_settings().sse_poll_seconds
    factory = database.session_factory()

    def events() -> Iterator[str]:
        """Server-Sent Events stream of new notifications.

        Polls the database every `sse_poll_seconds` and sends each new notification as an
        `event: notification` message. `after_id` resumes after the last one the client saw.
        """
        last = after_id
        yield "retry: 3000\n\n"
        while True:
            with factory() as s:
                rows = s.scalars(
                    select(Notification)
                    .where(Notification.user_id == user_id, Notification.id > last)
                    .order_by(Notification.id)
                ).all()
            for n in rows:
                last = n.id
                data = NotificationOut.model_validate(n).model_dump_json()
                yield f"id: {n.id}\nevent: notification\ndata: {data}\n\n"
            yield ": keep-alive\n\n"
            time.sleep(poll)

    return StreamingResponse(events(), media_type="text/event-stream")
