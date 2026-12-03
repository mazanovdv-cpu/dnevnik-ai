"""Метрики и три PNG. Публикация дашборда — только с флагом --publish."""

from __future__ import annotations

import math
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from simulate_data import seed_simulated_posts  # noqa: E402

from app.analytics.dashboard import build_dashboard_post, posts_for_dashboard  # noqa: E402
from app.analytics.metrics import compute_audience_pressure, compute_independence_score  # noqa: E402
from app.channels.vk.publisher import VKPublishError, VKPublisher  # noqa: E402
from app.db import get_db, init_db  # noqa: E402
from app.models.constants import utcnow  # noqa: E402
from app.models.post import Post  # noqa: E402


def _real_post() -> int:
    with get_db() as session:
        post = Post(
            date=utcnow(),
            theme="живой день",
            style="тихий",
            mood="coziness",
            format="sketch",
            metrics={"likes": 4, "comments": 1, "reach": 80},
            published=True,
            published_at=utcnow(),
            is_simulated=False,
            verification_status="approved",
            text=None,
        )
        session.add(post)
        session.flush()
        return post.id


def main() -> int:
    init_db()
    real_id = _real_post()
    simulated = seed_simulated_posts()
    if not 10 <= len(simulated) <= 20:
        print(f"ожидали 10–20 симулированных, получили {len(simulated)}", file=sys.stderr)
        return 1
    with get_db() as session:
        real = session.get(Post, real_id)
        if real is None or real.is_simulated:
            print("живой пост задет симулятором", file=sys.stderr)
            return 1
    posts = posts_for_dashboard()
    pressure = compute_audience_pressure(posts)
    if not any(item["audience_pressure"] is not None for item in pressure):
        print("audience_pressure пустой: у симулированных постов нет откликов", file=sys.stderr)
        return 1
    scores = compute_independence_score(posts)
    numeric = [item["independence_score"] for item in scores if item["independence_score"] is not None]
    if not numeric:
        print("independence_score ни у одного поста не посчитан", file=sys.stderr)
        return 1
    for value in numeric:
        if isinstance(value, float) and math.isnan(value):
            print("independence_score равен NaN", file=sys.stderr)
            return 1
        if not 0 <= float(value) <= 1:
            print(f"independence_score вне 0–1: {value}", file=sys.stderr)
            return 1
    bundle = build_dashboard_post(posts)
    text = bundle["text"]
    print(text)
    print("---")
    if "Черновики ИИ" not in text or not any(char.isdigit() for char in text):
        print("в тексте дашборда нет цифр", file=sys.stderr)
        return 1
    for path in bundle["image_paths"]:
        file = Path(path)
        if not file.is_file() or file.stat().st_size < 1000:
            print(f"график не записан: {path}", file=sys.stderr)
            return 1
        print(path)
    print(f"independence_score: min {min(numeric):.3f}, max {max(numeric):.3f}, точек {len(numeric)}")
    if "--publish" not in sys.argv:
        return 0
    try:
        result = VKPublisher.from_settings().publish_with_images(text, bundle["image_paths"])
    except VKPublishError as exc:
        print(f"публикация дашборда не удалась: {exc}", file=sys.stderr)
        return 1
    print(f"дашборд: {result['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
