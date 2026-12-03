"""FastAPI-приложение. Планировщик стартует вместе с процессом."""

import logging
from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI

from app.config import settings
from app.db import init_db
from app.logging_setup import configure_logging, log_event
from app.scheduler.jobs import register_jobs
from app.verification.telegram_bot import start_polling, stop_polling

configure_logging(settings.log_level, settings.log_jsonl_path)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    log_event(logger, logging.INFO, "db_ready", "Схема SQLite готова")
    scheduler = AsyncIOScheduler(timezone=settings.tz)
    register_jobs(scheduler)
    scheduler.start()
    log_event(
        logger,
        logging.INFO,
        "scheduler_started",
        "Планировщик запущен",
        jobs=[job.id for job in scheduler.get_jobs()],
    )
    app.state.scheduler = scheduler
    bot = None
    try:
        bot = await start_polling()
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "telegram_bot_failed",
            "Бот аудита не стартовал",
            error=" ".join(f"{type(exc).__name__}: {exc}".split())[:200],
        )
    try:
        yield
    finally:
        await stop_polling(bot)
        scheduler.shutdown(wait=False)
        log_event(logger, logging.INFO, "scheduler_stopped", "Планировщик остановлен")


app = FastAPI(title="Дневник одного ИИ", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
