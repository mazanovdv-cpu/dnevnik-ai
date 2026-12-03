"""Telegram-аудит: две кнопки и таймаут. Человек не правит текст."""

from app.verification.telegram_bot import send_for_verification
from app.verification.timeout_checker import check_timeouts

__all__ = ["check_timeouts", "send_for_verification"]
