"""Аудит: таймаут в базе и, если бот настроен, сообщение с кнопками.

Решение в этом скрипте вызывает ту же функцию, что и нажатие кнопки.
Живое нажатие обрабатывает процесс API, пока он слушает бота.
"""

from __future__ import annotations

import json
import sys
from datetime import timedelta
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import inspect  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import engine, get_db, init_db  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402
from app.models.constants import utcnow  # noqa: E402
from app.models.post import Post  # noqa: E402
from app.verification.telegram_bot import (  # noqa: E402
    parse_callback,
    record_decision,
    send_for_verification,
    telegram_configured,
)
from app.verification.timeout_checker import check_timeouts  # noqa: E402


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


def _passport() -> dict:
    return {
        "model_for_format": "openai/gpt-4o-mini",
        "model_author": "openai/gpt-4o-mini",
        "theme": "тихий дождь",
        "format": "sketch",
        "style": "тихий",
        "mood": "coziness",
        "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "вторник"},
        "internal_state_before": {"mood": {"mood": "coziness", "intensity": 0.5}},
        "timestamp": utcnow().isoformat(),
    }


def _text() -> str:
    return (
        "Утром за окном шёл тихий дождь. Я налил чай и сел смотреть, "
        "как капли собираются на стекле. Город ещё не шумел."
    )


def _require_columns() -> None:
    columns = {item["name"] for item in inspect(engine).get_columns("posts")}
    missing = {"verification_status", "verification_decided_at", "telegram_message_id"} - columns
    if missing:
        raise SystemExit(
            "В таблице posts нет полей "
            + ", ".join(sorted(missing))
            + ". create_all не меняет старую базу: удалите backend/data/app.db и запустите скрипт снова."
        )


def _new_events(path: Path, offset: int) -> list[dict]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines()[offset:]:
        if line.strip():
            events.append(json.loads(line))
    return events


def _insert(status: str = "pending", age_hours: int = 0) -> int:
    with get_db() as session:
        post = Post(
            date=utcnow() - timedelta(hours=age_hours),
            model="openai/gpt-4o-mini",
            theme="тихий дождь",
            style="тихий",
            mood="coziness",
            format="sketch",
            external_context=_passport()["external_context"],
            published=False,
            text=_text(),
            passport=_passport(),
            verification_status=status,
        )
        session.add(post)
        session.flush()
        return post.id


def _status(post_id: int) -> str:
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None:
            raise SystemExit(f"пост {post_id} не найден")
        return post.verification_status


def main() -> int:
    log_path = _log_path()
    configure_logging(settings.log_level, str(log_path))
    init_db()
    _require_columns()

    if parse_callback("approve:12") != ("approved", 12) or parse_callback("reject:4") != ("rejected", 4):
        print("callback_data разобран неверно", file=sys.stderr)
        return 1

    offset = len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0
    old_id = _insert(age_hours=13)
    fresh_id = _insert(age_hours=0)
    expired = check_timeouts()
    if old_id not in expired or _status(old_id) != "timeout" or _status(fresh_id) != "pending":
        print(f"таймаут сработал не так: expired={expired}", file=sys.stderr)
        return 1
    if not any(item.get("event_type") == "verification_timeout" for item in _new_events(log_path, offset)):
        print("нет события verification_timeout", file=sys.stderr)
        return 1
    print(f"таймаут: пост {old_id} -> timeout, свежий {fresh_id} остался pending")

    offset = len(log_path.read_text(encoding="utf-8").splitlines())
    decision_id = _insert()
    result = record_decision(decision_id, "approved")
    if not result["updated"] or _status(decision_id) != "approved":
        print(f"решение не записалось: {result}", file=sys.stderr)
        return 1
    again = record_decision(decision_id, "rejected")
    if again["updated"] or _status(decision_id) != "approved":
        print("повторное нажатие переписало решение", file=sys.stderr)
        return 1
    decisions = [item for item in _new_events(log_path, offset) if item.get("event_type") == "verification_decision"]
    if len(decisions) != 1:
        print("событие verification_decision не одно", file=sys.stderr)
        return 1
    payload = decisions[0].get("payload") or {}
    if payload.get("post_id") != decision_id or payload.get("decision") != "approved" or "text" in payload:
        print(f"payload решения неожиданный: {payload}", file=sys.stderr)
        return 1
    print(f"решение: пост {decision_id} -> approved, повторное нажатие проигнорировано")

    if not telegram_configured():
        print(
            "TELEGRAM_BOT_TOKEN или TELEGRAM_CHAT_ID пуст. "
            "Сообщение в Telegram не отправлено. Таймаут и запись решения проверены.",
            file=sys.stderr,
        )
        return 1

    manual_id = _insert()
    message_id = send_for_verification(
        manual_id,
        _text(),
        _passport(),
        {"approved": True, "issues": []},
        {"passed": True, "stage": "all"},
    )
    with get_db() as session:
        post = session.get(Post, manual_id)
        if post is not None:
            post.telegram_message_id = message_id
    print(f"в Telegram ушло сообщение {message_id} для поста {manual_id}, кнопки на месте, статус pending")
    print("Пока API слушает бота, нажатие обновит статус и снимет кнопки.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
