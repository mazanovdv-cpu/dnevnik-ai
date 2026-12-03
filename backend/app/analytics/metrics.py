"""Чистые метрики дашборда. Формулы — в docs/data-schema.md и docs/metrics.md."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from app.models.constants import MOODS

_AXES = ("theme", "style", "mood", "format")
_MOOD_INDEX = {name: index for index, name in enumerate(MOODS)}
_MOOD_SPAN = max(len(MOODS) - 1, 1)
# Соседний шаг по шкале настроений — обычный ход. Скачок — разрыв больше двух делений.
JUMP_THRESHOLD = 2


def compute_independence_score(posts: list) -> list[dict]:
    """Для каждого поста: векторы, самостоятельность и дата.

    Окно аудитории — посты строго раньше текущего. Нет реакций или нечего
    сравнивать — independence_score равен None, не нулю.
    """
    ordered = sorted(posts, key=_when)
    result: list[dict] = []
    for index, post in enumerate(ordered):
        window = ordered[:index]
        audience = _audience_vector(window)
        actual = _actual_vector(post)
        score = _independence(audience, actual)
        result.append(
            {
                "date": _when(post),
                "audience_desired_vector": audience,
                "actual_vector": actual,
                "independence_score": score,
                "audience_pressure": _audience_pressure(window),
                "actual_choice": _actual_choice(post),
            }
        )
    return result


def compute_audience_pressure(posts: list) -> list[dict]:
    """Толчок аудитории и выбор ИИ на одной шкале 0–1.

    Давление — тепло-взвешенное положение прошлых постов на шкале настроений.
    Выбор ИИ — настроение этого поста на той же шкале. Нет прошлых откликов —
    audience_pressure равен None.
    """
    ordered = sorted(posts, key=_when)
    result: list[dict] = []
    for index, post in enumerate(ordered):
        result.append(
            {
                "date": _when(post),
                "audience_pressure": _audience_pressure(ordered[:index]),
                "actual_choice": _actual_choice(post),
            }
        )
    return result


def is_mood_jump(previous: str | None, current: str | None) -> bool:
    """True, если соседние настроения разошлись больше чем на JUMP_THRESHOLD шагов."""
    if previous not in _MOOD_INDEX or current not in _MOOD_INDEX:
        return False
    return abs(_MOOD_INDEX[current] - _MOOD_INDEX[previous]) > JUMP_THRESHOLD


def compute_mood_timeline(posts: list, days: int = 7) -> list[dict]:
    """Настроение постов за последние days от самой поздней даты.

    is_jump считается по ряду, а не по флагу в базе: |индекс сегодня − индекс
    предыдущей точки| > JUMP_THRESHOLD. Два поста одного дня сравниваются как соседи.
    """
    dated = [post for post in posts if _when(post) is not None and _label(post, "mood")]
    if not dated:
        return []
    latest = max(_when(post) for post in dated)
    start = latest - timedelta(days=days)
    chosen = [post for post in dated if _when(post) >= start]
    chosen.sort(key=_when)
    timeline: list[dict] = []
    previous: str | None = None
    for post in chosen:
        mood = _label(post, "mood")
        timeline.append(
            {
                "date": _when(post),
                "mood": mood,
                "is_jump": is_mood_jump(previous, mood),
            }
        )
        if mood in _MOOD_INDEX:
            previous = mood
    return timeline


def compute_mood_engagement(posts: list) -> dict:
    """Средний engagement_rate по настроению. Посты без охвата не входят."""
    buckets: dict[str, list[float]] = {}
    for post in posts:
        mood = _label(post, "mood")
        rate = compute_engagement_rate(post)
        if not mood or rate is None:
            continue
        buckets.setdefault(mood, []).append(rate)
    return {mood: sum(values) / len(values) for mood, values in buckets.items()}


def compute_engagement_rate(post: dict) -> float | None:
    """(лайки + комментарии) / охват. Нет reach или reach <= 0 — None."""
    metrics = post.get("metrics") if isinstance(post, dict) else None
    if not isinstance(metrics, dict):
        return None
    reach = _number(metrics.get("reach"))
    if reach is None or reach <= 0:
        return None
    likes = _number(metrics.get("likes")) or 0.0
    comments = _number(metrics.get("comments")) or 0.0
    return (likes + comments) / reach


def compute_theme_distribution(posts: list) -> dict:
    """Доля каждой темы. Лайки вес не дают."""
    counts: dict[str, int] = {}
    for post in posts:
        theme = _label(post, "theme")
        if theme:
            counts[theme] = counts.get(theme, 0) + 1
    total = sum(counts.values())
    if total == 0:
        return {}
    return {theme: count / total for theme, count in counts.items()}


def delta_trend(scores: list[dict]) -> float | None:
    """Разница самостоятельности с предыдущим постом, у которого она посчитана."""
    values = [item["independence_score"] for item in scores if _finite(item.get("independence_score"))]
    if len(values) < 2:
        return None
    return values[-1] - values[-2]


def _audience_vector(window: list) -> dict:
    weights: dict[str, dict[str, float]] = {axis: {} for axis in _AXES}
    for post in window:
        heat = _heat(post)
        if heat <= 0:
            continue
        for axis in _AXES:
            label = _label(post, axis)
            if not label:
                continue
            weights[axis][label] = weights[axis].get(label, 0.0) + heat
    vector: dict[str, dict[str, float]] = {}
    for axis, labels in weights.items():
        total = sum(labels.values())
        if total <= 0:
            continue
        vector[axis] = {key: value / total for key, value in labels.items()}
    return vector


def _audience_pressure(window: list) -> float | None:
    """0 — радость, 1 — ностальгия. Вес точки — тепло её отклика."""
    weighted = 0.0
    total = 0.0
    for post in window:
        heat = _heat(post)
        mood = _label(post, "mood")
        if heat <= 0 or mood not in _MOOD_INDEX:
            continue
        weighted += heat * _MOOD_INDEX[mood]
        total += heat
    if total <= 0:
        return None
    return weighted / total / _MOOD_SPAN


def _actual_choice(post: dict) -> float | None:
    mood = _label(post, "mood")
    if mood not in _MOOD_INDEX:
        return None
    return _MOOD_INDEX[mood] / _MOOD_SPAN


def _actual_vector(post: dict) -> dict:
    vector: dict[str, dict[str, float]] = {}
    for axis in _AXES:
        label = _label(post, axis)
        if label:
            vector[axis] = {label: 1.0}
    return vector


def _independence(audience: dict, actual: dict) -> float | None:
    cosines: list[float] = []
    for axis in _AXES:
        left = audience.get(axis) or {}
        right = actual.get(axis) or {}
        value = _cosine(left, right)
        if value is None:
            continue
        cosines.append(value)
    if not cosines:
        return None
    score = 1.0 - (sum(cosines) / len(cosines))
    if not _finite(score):
        return None
    return min(1.0, max(0.0, score))


def _cosine(left: dict, right: dict) -> float | None:
    if not left or not right:
        return None
    keys = set(left) | set(right)
    dot = sum(float(left.get(key, 0.0)) * float(right.get(key, 0.0)) for key in keys)
    left_norm = math.sqrt(sum(float(value) ** 2 for value in left.values()))
    right_norm = math.sqrt(sum(float(value) ** 2 for value in right.values()))
    if left_norm == 0 or right_norm == 0:
        return None
    value = dot / (left_norm * right_norm)
    if not _finite(value):
        return None
    return value


def _heat(post: dict) -> float:
    metrics = post.get("metrics") if isinstance(post, dict) else None
    if not isinstance(metrics, dict):
        return 0.0
    likes = _number(metrics.get("likes")) or 0.0
    comments = _number(metrics.get("comments")) or 0.0
    return likes + 2.0 * comments


def _label(post: dict, axis: str) -> str:
    if not isinstance(post, dict):
        return ""
    direct = post.get(axis)
    if direct:
        return str(direct)
    passport = post.get("passport")
    if isinstance(passport, dict) and passport.get(axis):
        return str(passport[axis])
    return ""


def _when(post: dict) -> datetime:
    if not isinstance(post, dict):
        return datetime.min.replace(tzinfo=timezone.utc)
    value = post.get("date")
    parsed = _as_utc(value)
    if parsed is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed


def _as_utc(value: object) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value:
        try:
            return _as_utc(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if _finite(number):
            return number
    return None


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
