"""Текст и картинки еженедельного поста «Черновики ИИ». Без вызова модели."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.analytics.charts import plot_independence_curve, plot_mood_engagement, plot_mood_timeline
from app.analytics.metrics import (
    compute_independence_score,
    compute_mood_engagement,
    compute_mood_timeline,
    compute_theme_distribution,
    delta_trend,
)
from app.config import BACKEND_ROOT
from app.db import get_db
from app.i18n.labels import translate_mood
from app.models.constants import MOODS, utcnow
from app.models.post import Post

_CHARTS = BACKEND_ROOT / "data" / "charts"


def posts_for_dashboard(days: int = 14) -> list[dict]:
    """Живые опубликованные и симулированные посты за окно. Текст поста не отдаётся."""
    start = utcnow() - timedelta(days=days)
    with get_db() as session:
        rows = session.query(Post).filter(Post.date >= start).all()
        return [post_to_dict(row) for row in rows if row.is_simulated or row.published]


def post_to_dict(post: Post) -> dict:
    return {
        "id": post.id,
        "date": _aware(post.date),
        "theme": post.theme,
        "style": post.style,
        "mood": post.mood,
        "format": post.format,
        "metrics": post.metrics or {},
        "is_jump": bool(post.is_jump),
        "is_simulated": bool(post.is_simulated),
        "published": bool(post.published),
        "passport": post.passport or {},
    }


def build_dashboard_text(posts: list, metrics: dict) -> str:
    scores = metrics.get("scores") or []
    week = _in_week(scores)
    numeric = [item["independence_score"] for item in week if isinstance(item.get("independence_score"), float)]
    latest = numeric[-1] if numeric else None
    trend = delta_trend(week)
    themes = metrics.get("themes") or {}
    engagement = metrics.get("engagement") or {}
    jumps = int(metrics.get("jumps") or 0)
    simulated = sum(1 for post in posts if post.get("is_simulated"))
    live = len(posts) - simulated
    start, end = _period(posts)
    lines = [
        "Черновики ИИ",
        f"Период: {start} — {end}",
        "",
        _score_line(latest),
        _trend_line(trend),
        f"Темы: {_top_themes(themes)}",
        f"Сильнее всего откликается: {_top_mood(engagement)}",
        f"Скачков: {jumps}",
        f"Постов в расчёте: {len(posts)} (живых {live}, симулированных {simulated})",
        "",
        _conclusion(latest, trend, _top_mood_key(engagement), jumps),
    ]
    return "\n".join(lines)


def build_dashboard_post(posts: list) -> dict:
    scores = compute_independence_score(posts)
    week_posts = _week_posts(posts)
    week_scores = _in_week(scores)
    timeline = compute_mood_timeline(posts, days=7)
    engagement = compute_mood_engagement(week_posts)
    themes = compute_theme_distribution(week_posts)
    metrics = {
        "scores": scores,
        "themes": themes,
        "engagement": engagement,
        "jumps": sum(1 for item in timeline if item.get("is_jump")),
    }
    _CHARTS.mkdir(parents=True, exist_ok=True)
    images = [
        plot_independence_curve(week_scores, str(_CHARTS / "independence.png")),
        plot_mood_timeline(timeline, str(_CHARTS / "mood_timeline.png")),
        plot_mood_engagement(engagement, str(_CHARTS / "mood_engagement.png")),
    ]
    return {"text": build_dashboard_text(week_posts, metrics), "image_paths": images}


def _week_posts(posts: list) -> list[dict]:
    dated = [post for post in posts if isinstance(post.get("date"), datetime)]
    if not dated:
        return []
    latest = max(post["date"] for post in dated)
    start = latest - timedelta(days=7)
    return [post for post in dated if post["date"] >= start]


def _in_week(scores: list[dict]) -> list[dict]:
    dated = [item for item in scores if isinstance(item.get("date"), datetime)]
    if not dated:
        return []
    latest = max(item["date"] for item in dated)
    start = latest - timedelta(days=7)
    return [item for item in dated if item["date"] >= start]


def _score_line(latest: float | None) -> str:
    if latest is None:
        return "Самостоятельность за неделю: пока не из чего считать"
    return f"Самостоятельность за неделю: {latest:.2f}"


def _trend_line(trend: float | None) -> str:
    if trend is None:
        return "Тренд: нет предыдущего поста для сравнения"
    sign = "+" if trend > 0 else ""
    return f"Тренд: {sign}{trend:.2f}"


def _top_themes(themes: dict) -> str:
    if not themes:
        return "нет тем"
    ordered = sorted(themes.items(), key=lambda item: (-item[1], item[0]))[:3]
    return ", ".join(f"{name} {share * 100:.0f}%" for name, share in ordered)


def _top_mood_key(engagement: dict) -> str:
    if not engagement:
        return ""
    return max(engagement, key=lambda mood: (engagement[mood], -MOODS.index(mood) if mood in MOODS else 0))


def _top_mood(engagement: dict) -> str:
    mood = _top_mood_key(engagement)
    if not mood:
        return "нет постов с охватом"
    return f"{translate_mood(mood)} ({engagement[mood]:.2f})"


def _conclusion(latest: float | None, trend: float | None, mood: str, jumps: int) -> str:
    if latest is None:
        first = "За неделю ещё не с чем сравнить выбор автора: прошлых реакций нет."
    elif latest >= 0.5:
        first = f"За неделю автор чаще расходился с тем, что аудитория уже подогрела: самостоятельность {latest:.2f}."
    else:
        first = f"За неделю выбор автора ближе к разогретому аудиторией: самостоятельность {latest:.2f}."
    if trend is None:
        second = "Тренд между двумя последними постами ещё не сложился."
    elif trend > 0:
        second = "К концу периода зазор с аудиторией вырос."
    elif trend < 0:
        second = "К концу периода автор снова ближе к разогретому."
    else:
        second = "Зазор с предыдущим постом не изменился."
    mood_name = translate_mood(mood) if mood else "без явного лидера"
    third = f"Сильнее откликается «{mood_name}». Скачков: {jumps}."
    return " ".join((first, second, third))


def _period(posts: list) -> tuple[str, str]:
    dates = [post["date"] for post in posts if isinstance(post.get("date"), datetime)]
    if not dates:
        today = utcnow().strftime("%d.%m.%Y")
        return today, today
    return min(dates).strftime("%d.%m.%Y"), max(dates).strftime("%d.%m.%Y")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
