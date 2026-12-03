"""16 фиктивных постов для графиков. Живые строки не изменяет.

Повторный запуск удаляет только записи с is_simulated=True и создаёт тот же набор.
Сид фиксирован: 42.
"""

from __future__ import annotations

import random
import sys
from datetime import timedelta
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import inspect  # noqa: E402

from app.analytics.metrics import is_mood_jump  # noqa: E402
from app.db import engine, get_db, init_db  # noqa: E402
from app.models.constants import MOODS, POST_FORMATS, utcnow  # noqa: E402
from app.models.post import Post  # noqa: E402

_SEED = 42
_COUNT = 16
_THEMES = ("дождь", "город", "чай", "окно", "память")
_STYLES = ("тихий", "резкий", "тёплый")


def seed_simulated_posts() -> list[int]:
    init_db()
    columns = {item["name"] for item in inspect(engine).get_columns("posts")}
    if "is_simulated" not in columns:
        raise SystemExit(
            "В posts нет поля is_simulated. Удалите backend/data/app.db: "
            "create_all не меняет старую таблицу."
        )
    rng = random.Random(_SEED)
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    ids: list[int] = []
    previous_mood: str | None = None
    with get_db() as session:
        session.query(Post).filter(Post.is_simulated.is_(True)).delete()
        for index in range(_COUNT):
            mood = MOODS[index % len(MOODS)]
            theme = _THEMES[index % len(_THEMES)]
            style = _STYLES[index % len(_STYLES)]
            post_format = POST_FORMATS[index % len(POST_FORMATS)]
            likes = rng.randint(0, 20)
            comments = rng.randint(0, 5)
            reach = 50 + rng.randint(10, 200)
            moment = now - timedelta(days=_COUNT - 1 - index)
            post = Post(
                date=moment,
                model="openai/gpt-4o-mini",
                theme=theme,
                style=style,
                mood=mood,
                format=post_format,
                external_context={"weather": "облачно, +5", "news": "—", "weekday": "tuesday"},
                metrics={"likes": likes, "comments": comments, "reach": reach},
                is_jump=is_mood_jump(previous_mood, mood),
                is_simulated=True,
                published=True,
                published_at=moment,
                text=None,
                verification_status="approved",
                passport={
                    "model_for_format": "openai/gpt-4o-mini",
                    "model_author": "openai/gpt-4o-mini",
                    "theme": theme,
                    "style": style,
                    "mood": mood,
                    "format": post_format,
                },
            )
            session.add(post)
            session.flush()
            ids.append(post.id)
            previous_mood = mood
    return ids


def main() -> int:
    ids = seed_simulated_posts()
    print(f"симулировано {len(ids)} постов, is_simulated=True, id {ids[0]}–{ids[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
