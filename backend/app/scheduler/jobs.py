"""Расписание. Ежедневный пост собирает оркестратор, метрики читает VK.

Раз в час проверяется таймаут аудита. По понедельникам публикуется дашборд.
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.analytics.dashboard import build_dashboard_post, posts_for_dashboard
from app.channels.vk import VKPublisher, publish_approved_posts
from app.channels.vk.comments import VKComments
from app.config import settings
from app.db import get_db
from app.logging_setup import log_event
from app.models.constants import utcnow
from app.models.post import Post
from app.orchestrator import Orchestrator
from app.verification.timeout_checker import check_timeouts

logger = logging.getLogger(__name__)


async def daily_post() -> None:
    try:
        result = Orchestrator().generate_post()
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "daily_post_error",
            "Ежедневный пост не собран",
            error=" ".join(f"{type(exc).__name__}: {exc}".split())[:200],
        )
        return
    if not result:
        log_event(logger, logging.ERROR, "daily_post_error", "Ежедневный пост не собран")
        return
    if result.get("rejected"):
        log_event(
            logger,
            logging.INFO,
            "daily_post_rejected",
            "Ежедневный пост не прошёл проверку",
            stage=result.get("stage") or "",
            category=result.get("category") or "",
        )
        return
    log_event(
        logger,
        logging.INFO,
        "daily_post_ready",
        "Ежедневный пост ждёт аудитора",
        post_id=result.get("post_id"),
        status=result.get("status") or "",
        text_length=len(result.get("text") or ""),
    )


async def read_comments() -> None:
    log_event(logger, logging.INFO, "read_comments_stub", "Слот чтения комментариев")


async def collect_metrics() -> None:
    """Лайки и число комментариев у уже опубликованных постов. Сбой VK пост не ломает."""
    owner_id = _group_owner()
    if owner_id is None:
        log_event(logger, logging.INFO, "metrics_collection_skipped", "Нет VK_GROUP_ID", post_id=None)
        return
    with get_db() as session:
        rows = [
            (row.id, row.vk_post_id)
            for row in session.query(Post).filter(Post.published_at.isnot(None)).all()
        ]
    client = VKComments.from_settings()
    updated = 0
    skipped = 0
    for db_id, vk_post_id in rows:
        if not vk_post_id:
            skipped += 1
            log_event(
                logger,
                logging.INFO,
                "metrics_collection_skipped",
                "У поста нет id записи VK",
                post_id=db_id,
            )
            continue
        client.fetch_comments(int(vk_post_id), owner_id)
        if client.comments_unavailable:
            skipped += 1
            log_event(
                logger,
                logging.INFO,
                "metrics_collection_skipped",
                "Комментарии недоступны",
                post_id=db_id,
                error_code=client.last_error_code,
            )
            continue
        likes = client.fetch_likes(int(vk_post_id), owner_id)
        _store_metrics(db_id, likes, client.last_comment_count)
        updated += 1
    log_event(
        logger,
        logging.INFO,
        "metrics_collected",
        "Метрики постов обновлены",
        updated=updated,
        skipped=skipped,
    )


async def weekly_dashboard() -> None:
    posts = posts_for_dashboard()
    if not posts:
        log_event(logger, logging.INFO, "dashboard_skipped", "Дашборд не собран: нет постов за окно")
        return
    bundle = build_dashboard_post(posts)
    try:
        result = VKPublisher.from_settings().publish_with_images(bundle["text"], bundle["image_paths"])
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "dashboard_publish_error",
            "Дашборд не опубликован",
            image_count=len(bundle["image_paths"]),
            text_length=len(bundle["text"]),
            error=" ".join(str(exc).split())[:200],
        )
        return
    log_event(
        logger,
        logging.INFO,
        "dashboard_published",
        "Дашборд опубликован в тестовой группе",
        vk_post_id=result["post_id"],
        url=result["url"],
        image_count=len(bundle["image_paths"]),
        text_length=len(bundle["text"]),
        post_count=len(posts),
    )


async def publish_approved() -> None:
    result = publish_approved_posts()
    log_event(
        logger,
        logging.INFO,
        "vk_publish_tick",
        "Проверена очередь публикации",
        published=len(result["published"]),
        failed=len(result["failed"]),
    )


async def verification_timeouts() -> None:
    expired = check_timeouts()
    log_event(
        logger,
        logging.INFO,
        "verification_timeout_tick",
        "Проверен таймаут аудита",
        expired=len(expired),
    )


def _group_owner() -> int | None:
    raw = (settings.vk_group_id or "").strip()
    if not raw:
        return None
    try:
        return -abs(int(raw))
    except ValueError:
        return None


def _store_metrics(post_id: int, likes: int, comments: int) -> None:
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None:
            return
        current = dict(post.metrics or {})
        current["likes"] = likes
        current["comments"] = comments
        current["collected_at"] = utcnow().isoformat()
        post.metrics = current


def register_jobs(scheduler: AsyncIOScheduler) -> None:
    tz = settings.tz
    scheduler.add_job(
        daily_post,
        CronTrigger(
            hour=settings.daily_post_hour,
            minute=settings.daily_post_minute,
            timezone=tz,
        ),
        id="daily_post",
        replace_existing=True,
    )
    scheduler.add_job(
        read_comments,
        IntervalTrigger(minutes=settings.comments_interval_minutes, timezone=tz),
        id="read_comments",
        replace_existing=True,
    )
    scheduler.add_job(
        collect_metrics,
        IntervalTrigger(minutes=settings.comments_interval_minutes, timezone=tz),
        id="collect_metrics",
        replace_existing=True,
        next_run_time=datetime.now(ZoneInfo(tz)),
    )
    scheduler.add_job(
        weekly_dashboard,
        CronTrigger(
            day_of_week=settings.weekly_dashboard_day,
            hour=settings.weekly_dashboard_hour,
            minute=settings.weekly_dashboard_minute,
            timezone=tz,
        ),
        id="weekly_dashboard",
        replace_existing=True,
    )
    scheduler.add_job(
        verification_timeouts,
        IntervalTrigger(hours=1, timezone=tz),
        id="verification_timeouts",
        replace_existing=True,
    )
    scheduler.add_job(
        publish_approved,
        IntervalTrigger(minutes=5, timezone=tz),
        id="publish_approved_posts",
        replace_existing=True,
    )
