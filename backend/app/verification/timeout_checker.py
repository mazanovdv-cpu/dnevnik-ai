"""Просроченный аудит закрывается сам. Человек к этому моменту ничего не нажал."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import settings
from app.db import get_db
from app.logging_setup import log_event
from app.models.constants import utcnow
from app.models.post import Post

logger = logging.getLogger(__name__)


def check_timeouts(now: datetime | None = None) -> list[int]:
    """pending старше verification_timeout_hours становятся timeout. Возвращает их id."""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    cutoff = moment - timedelta(hours=settings.verification_timeout_hours)
    expired: list[int] = []
    with get_db() as session:
        rows = session.scalars(select(Post).where(Post.verification_status == "pending")).all()
        for post in rows:
            created = post.date
            if created is None:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created > cutoff:
                continue
            post.verification_status = "timeout"
            post.verification_decided_at = moment
            post.rejected_reason = "verification_timeout"
            expired.append(post.id)
    for post_id in expired:
        log_event(
            logger,
            logging.INFO,
            "verification_timeout",
            "Аудитор не ответил, пост закрыт по таймауту",
            post_id=post_id,
            status="timeout",
        )
    return expired
