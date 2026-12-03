"""Очередь публикации: чужие статусы не уходят, ошибка VK не снимает approved.

Живая стена — только если заданы VK_TOKEN и VK_GROUP_ID.
Неверный токен проверяется отдельным постом и не использует настоящий ключ.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import inspect  # noqa: E402

from app.channels.vk import VKPublisher, publish_approved_posts  # noqa: E402
from app.channels.vk.publisher import build_wall_message  # noqa: E402
from app.i18n.labels import translate_format, translate_model, translate_mood  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import engine, get_db, init_db  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402
from app.models.constants import utcnow  # noqa: E402
from app.models.post import Post  # noqa: E402
from app.verification.telegram_bot import build_message  # noqa: E402


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


def _require_columns() -> None:
    columns = {item["name"] for item in inspect(engine).get_columns("posts")}
    missing = {"published_at", "publish_attempts", "verification_status"} - columns
    if missing:
        raise SystemExit(
            "В posts нет полей "
            + ", ".join(sorted(missing))
            + ". Удалите backend/data/app.db: create_all не меняет старую таблицу."
        )


def _insert(status: str) -> int:
    with get_db() as session:
        post = Post(
            date=utcnow(),
            theme="тихий дождь",
            style="тихий",
            mood="coziness",
            format="sketch",
            external_context={"weather": "облачно, +5", "news": "—", "weekday": "вторник"},
            published=False,
            text=(
                "Утром за окном шёл тихий дождь. Я налил чай и смотрел, "
                "как капли собираются на стекле."
            ),
            passport={
                "model_curator": "openai/gpt-4o-mini",
                "model_for_format": "openai/gpt-4o-mini",
                "model_author": "openai/gpt-4o-mini",
                "format": "sketch",
                "mood": "coziness",
                "theme": "тихий дождь",
                "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "вторник"},
            },
            verification_status=status,
            publish_attempts=0,
        )
        session.add(post)
        session.flush()
        return post.id


def _row(post_id: int) -> Post:
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None:
            raise SystemExit(f"пост {post_id} не найден")
        session.expunge(post)
        return post


def _events(path: Path, offset: int) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()[offset:] if line.strip()]


def _check_labels() -> None:
    passport = {
        "model_for_format": "openai/gpt-4o-mini",
        "format": "sketch",
        "mood": "coziness",
        "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "tuesday"},
    }
    message = build_wall_message("Тихий дождь за окном.", passport)
    expected = (
        "Модель ИИ: openai/gpt-4o-mini\n"
        "Форма творчества: Текстовая зарисовка\n"
        "Настроение: уют\n"
        "Повод: погода: облачно, +5, новости: —, день недели: вторник"
    )
    if expected not in message:
        raise SystemExit(f"старый паспорт сломался:\n{message}")
    fresh = build_wall_message(
        "Тихий дождь за окном.",
        {
            "model_curator": "openai/gpt-4o-mini",
            "model_author": "deepseek/deepseek-chat",
            "model_for_format": "deepseek/deepseek-chat",
            "model_illustrator": "black-forest-labs/flux.2-klein-4b",
            "format": "sketch",
            "mood": "coziness",
            "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "tuesday"},
        },
    )
    fresh_expected = (
        "Модель ИИ (Куратор): openai/gpt-4o-mini\n"
        "Текст писал (Автор): deepseek/deepseek-chat\n"
        "Иллюстрация: black-forest-labs/flux.2-klein-4b\n"
        "Форма творчества: Текстовая зарисовка\n"
        "Настроение: уют\n"
        "Повод: погода: облачно, +5, новости: —, день недели: вторник"
    )
    if fresh_expected not in fresh:
        raise SystemExit(f"новый паспорт не собрался:\n{fresh}")
    without_picture = build_wall_message(
        "Тихий дождь за окном.",
        {
            "model_curator": "openai/gpt-4o-mini",
            "model_author": "openai/gpt-4o-mini",
            "format": "sketch",
            "mood": "coziness",
            "external_context": {},
        },
    )
    if "Иллюстрация:" in without_picture:
        raise SystemExit(f"строка иллюстрации без художника:\n{without_picture}")
    audit = build_message(
        "Тихий дождь за окном.",
        {
            "model_curator": "openai/gpt-4o-mini",
            "model_author": "deepseek/deepseek-chat",
            "model_illustrator": "black-forest-labs/flux.2-klein-4b",
            "format": "sketch",
            "theme": "тихий дождь",
            "style": "тихий",
            "mood": "coziness",
            "external_context": {},
        },
        {"approved": True, "issues": []},
        {"stage": "llm", "passed": True},
    )
    for line in (
        "Модель ИИ (Куратор): openai/gpt-4o-mini",
        "Текст писал (Автор): deepseek/deepseek-chat",
        "Иллюстрация: black-forest-labs/flux.2-klein-4b",
    ):
        if line not in audit:
            raise SystemExit(f"в сообщении аудитору нет строки {line}:\n{audit}")
    if translate_model("openai/gpt-4o-mini") != "openai/gpt-4o-mini":
        raise SystemExit("название модели должно остаться model_id")
    if translate_model("vendor/unknown") != "vendor/unknown":
        raise SystemExit("неизвестная модель должна остаться как есть")
    if translate_format("comic") != "comic" or translate_mood("wonder") != "wonder":
        raise SystemExit("неизвестный формат или настроение должны остаться как есть")
    print(message)


def _hold_other_approved(keep: set[int]) -> list[int]:
    """Чужие approved не должны попасть под тестовый токен."""
    held: list[int] = []
    with get_db() as session:
        rows = (
            session.query(Post)
            .filter(Post.verification_status == "approved", Post.published_at.is_(None))
            .all()
        )
        for row in rows:
            if row.id in keep:
                continue
            row.verification_status = "approved_hold"
            held.append(row.id)
    return held


def _release_held(held: list[int]) -> None:
    with get_db() as session:
        for post_id in held:
            post = session.get(Post, post_id)
            if post is not None and post.verification_status == "approved_hold":
                post.verification_status = "approved"


def main() -> int:
    _check_labels()
    print("---")
    log_path = _log_path()
    configure_logging(settings.log_level, str(log_path))
    init_db()
    _require_columns()

    kept = {name: _insert(name) for name in ("pending", "rejected", "timeout")}
    broken = _insert("approved")
    held = _hold_other_approved({broken})
    offset = len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0
    bad = VKPublisher("bad-token", "1")
    try:
        for _ in range(3):
            publish_approved_posts(bad)
    finally:
        _release_held(held)
    row = _row(broken)
    if row.verification_status != "publish_failed" or row.publish_attempts != 3 or row.published_at is not None:
        print(
            f"ошибка VK обработана не так: status={row.verification_status} "
            f"attempts={row.publish_attempts}",
            file=sys.stderr,
        )
        return 1
    for status, post_id in kept.items():
        other = _row(post_id)
        if other.verification_status != status or other.published_at is not None or other.publish_attempts:
            print(f"статус {status} был задет публикацией", file=sys.stderr)
            return 1
    errors = [item for item in _events(log_path, offset) if item.get("event_type") == "vk_publish_error"]
    if len(errors) != 3:
        print(f"ожидали 3 vk_publish_error, получили {len(errors)}", file=sys.stderr)
        return 1
    dumped = json.dumps(errors, ensure_ascii=False)
    if "тихий дождь" in dumped or "капли" in dumped:
        print("в лог ошибки попал текст поста", file=sys.stderr)
        return 1
    print(f"неверный токен: пост {broken} -> publish_failed после 3 попыток; pending/rejected/timeout не опубликованы")

    token = (settings.vk_token or settings.vk_community_token).strip()
    group = settings.vk_group_id.strip()
    if not token or not group:
        print(
            "VK_TOKEN или VK_GROUP_ID пуст. На стену ничего не отправлено. "
            "Очередь и обработка ошибки проверены.",
            file=sys.stderr,
        )
        return 1

    live = _insert("approved")
    held = _hold_other_approved({live})
    offset = len(log_path.read_text(encoding="utf-8").splitlines())
    try:
        result = publish_approved_posts()
    finally:
        _release_held(held)
    if result["published"] != [live]:
        print(f"живой пост не опубликован один: {result}", file=sys.stderr)
        return 1
    row = _row(live)
    if row.published_at is None or row.verification_status != "approved":
        print("published_at не заполнен", file=sys.stderr)
        return 1
    published = [item for item in _events(log_path, offset) if item.get("event_type") == "post_published"]
    if not published:
        print("нет события post_published", file=sys.stderr)
        return 1
    print(f"опубликован пост {live}: {published[-1].get('payload', {}).get('url')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
