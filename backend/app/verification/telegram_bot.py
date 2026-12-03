"""Telegram-аудит. Человек только одобряет или отклоняет, текст не правит.

Опрос бота идёт в том же цикле asyncio, что и FastAPI: библиотека 22 асинхронная,
а планировщик уже AsyncIOScheduler. Отдельный поток с вторым циклом не нужен.
Отправка сообщения из синхронного оркестратора сама поднимает короткий цикл.
"""

from __future__ import annotations

import asyncio
import html
import logging
import threading
from pathlib import Path

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import Application, CallbackQueryHandler, ContextTypes

from app.config import settings
from app.i18n.labels import passport_model_lines, translate_context, translate_format, translate_mood
from app.db import get_db, init_db
from app.logging_setup import log_event
from app.models.constants import utcnow
from app.models.post import Post

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_TEXT_LIMIT = 2500


class VerificationError(Exception):
    """Ошибку можно показать без трейсбека и без текста поста."""


def chat_id() -> str:
    return settings.telegram_chat_id.strip()


def telegram_configured() -> bool:
    return bool(settings.telegram_bot_token.strip() and chat_id())


def send_for_verification(
    post_id: int,
    text: str,
    passport: dict,
    editor_verdict: dict,
    safety_result: dict,
) -> str:
    """Отправляет пост аудитору и возвращает id сообщения."""
    if not telegram_configured():
        raise VerificationError("не заданы TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID")
    message_id = _run(
        _send(post_id, text, passport, editor_verdict, safety_result)
    )
    log_event(
        logger,
        logging.INFO,
        "verification_sent",
        "Пост отправлен аудитору",
        post_id=post_id,
        message_id=message_id,
        text_length=len(text),
    )
    return message_id


def record_decision(post_id: int, decision: str) -> dict:
    """Пишет одобрение или отказ, только если пост ещё pending."""
    if decision not in {"approved", "rejected"}:
        raise VerificationError("неизвестное решение")
    decided_at = utcnow()
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None:
            return {"updated": False, "post_id": post_id, "status": "missing"}
        if post.verification_status != "pending":
            return {"updated": False, "post_id": post_id, "status": post.verification_status}
        post.verification_status = decision
        post.verification_decided_at = decided_at
        if decision == "rejected":
            post.rejected_reason = "verification_rejected"
    payload = {
        "updated": True,
        "post_id": post_id,
        "decision": decision,
        "decided_at": decided_at.isoformat(),
        "status": decision,
    }
    log_event(
        logger,
        logging.INFO,
        "verification_decision",
        "Аудитор принял решение",
        post_id=post_id,
        decision=decision,
        decided_at=payload["decided_at"],
    )
    return payload


def parse_callback(data: str) -> tuple[str, int] | None:
    action, separator, raw_id = (data or "").partition(":")
    if separator != ":" or action not in {"approve", "reject"} or not raw_id.isdigit():
        return None
    decision = "approved" if action == "approve" else "rejected"
    return decision, int(raw_id)


def build_application() -> Application:
    application = Application.builder().token(settings.telegram_bot_token.strip()).build()
    application.add_handler(CallbackQueryHandler(on_callback, pattern=r"^(approve|reject):\d+$"))
    return application


async def start_polling() -> Application | None:
    """Запуск в lifespan. Без токена бот не стартует, /health остаётся доступен."""
    if not telegram_configured():
        log_event(
            logger,
            logging.INFO,
            "telegram_bot_skipped",
            "Бот не запущен: нет токена или chat id",
        )
        return None
    init_db()
    application = build_application()
    application.add_error_handler(_on_error)
    try:
        await application.initialize()
        await application.start()
        if application.updater is None:
            raise VerificationError("у бота нет updater")
        await application.updater.start_polling()
    except Exception:
        await application.shutdown()
        raise
    log_event(logger, logging.INFO, "telegram_bot_started", "Бот аудита слушает нажатия")
    return application


async def stop_polling(application: Application | None) -> None:
    if application is None:
        return
    if application.updater is not None:
        await application.updater.stop()
    await application.stop()
    await application.shutdown()
    log_event(logger, logging.INFO, "telegram_bot_stopped", "Бот аудита остановлен")


async def _on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log_event(
        logger,
        logging.ERROR,
        "telegram_bot_error",
        "Бот не обработал обновление",
        error=_short(context.error) if context.error else "",
    )


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    del context
    query = update.callback_query
    if query is None:
        return
    parsed = parse_callback(query.data or "")
    if parsed is None:
        await query.answer()
        return
    decision, post_id = parsed
    log_event(
        logger,
        logging.INFO,
        "verification_callback",
        "Нажата кнопка аудита",
        post_id=post_id,
        decision=decision,
    )
    try:
        result = record_decision(post_id, decision)
    except Exception as exc:
        await query.answer("Не удалось записать решение", show_alert=True)
        log_event(
            logger,
            logging.ERROR,
            "verification_decision_failed",
            "Нажатие не записано",
            post_id=post_id,
            error=_short(exc),
        )
        return
    if not result["updated"]:
        note = "Решение уже принято" if result.get("status") != "missing" else "Пост не найден"
        await query.answer(note, show_alert=True)
        return
    await query.answer()
    label = "✅ Одобрено" if decision == "approved" else "❌ Отклонено"
    previous = query.message.text if query.message is not None else ""
    try:
        await query.edit_message_text(f"{previous}\n\n{label}", reply_markup=None)
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "verification_edit_failed",
            "Решение записано, сообщение в чате не обновлено",
            post_id=post_id,
            error=_short(exc),
        )


def build_message(text: str, passport: dict, editor_verdict: dict, safety_result: dict) -> str:
    body = html.escape(text or "")
    if len(body) > _TEXT_LIMIT:
        body = body[:_TEXT_LIMIT] + "…"
    issues = editor_verdict.get("issues") if isinstance(editor_verdict, dict) else []
    if not isinstance(issues, list):
        issues = []
    issues_text = ", ".join(str(item) for item in issues[:10]) or "нет"
    context = translate_context(
        passport.get("external_context") if isinstance(passport, dict) else {}
    )
    rows = [
        "<b>Пост на проверку</b>",
        "",
        body,
        "",
        "<b>Паспорт</b>",
        *[
            _line(name, value)
            for name, value in passport_model_lines(passport if isinstance(passport, dict) else {})
        ],
        _line("Форма творчества", translate_format(passport.get("format"))),
        _line("theme", passport.get("theme")),
        _line("style", passport.get("style")),
        _line("Настроение", translate_mood(passport.get("mood"))),
        _line("Повод", context),
        "",
        "<b>Редактор</b>",
        _line("approved", bool(editor_verdict.get("approved")) if isinstance(editor_verdict, dict) else False),
        _line("issues", issues_text),
        "",
        "<b>Safety</b>",
        _line("stage", safety_result.get("stage") if isinstance(safety_result, dict) else ""),
        _line("passed", bool(safety_result.get("passed")) if isinstance(safety_result, dict) else False),
    ]
    return "\n".join(rows)


def keyboard(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ Одобрить", callback_data=f"approve:{post_id}"),
            InlineKeyboardButton("❌ Отклонить", callback_data=f"reject:{post_id}"),
        ]]
    )


async def _send(
    post_id: int,
    text: str,
    passport: dict,
    editor_verdict: dict,
    safety_result: dict,
) -> str:
    bot = Bot(settings.telegram_bot_token.strip())
    try:
        await bot.initialize()
        await _send_illustration(bot, passport)
        message = await bot.send_message(
            chat_id=chat_id(),
            text=build_message(text, passport, editor_verdict, safety_result),
            parse_mode="HTML",
            reply_markup=keyboard(post_id),
        )
    finally:
        await bot.shutdown()
    return str(message.message_id)


async def _send_illustration(bot: Bot, passport: dict) -> None:
    raw = passport.get("image_path") if isinstance(passport, dict) else ""
    path = Path(str(raw or ""))
    if not path.is_file():
        return
    try:
        with path.open("rb") as handle:
            await bot.send_photo(chat_id=chat_id(), photo=InputFile(handle, filename=path.name))
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "verification_photo_failed",
            "Текст уйдёт без картинки",
            error=_short(exc),
        )


def _line(name: str, value: object) -> str:
    return f"{name}: {html.escape(str(value if value is not None else ''))}"


def _short(exc: Exception) -> str:
    return " ".join(f"{type(exc).__name__}: {exc}".split())[:200]


def _run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict = {}

    def _thread() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    worker = threading.Thread(target=_thread)
    worker.start()
    worker.join()
    if "error" in box:
        raise box["error"]
    return box["value"]
