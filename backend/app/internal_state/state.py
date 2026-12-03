"""Внутренняя жизнь: инерция, слабый толчок аудитории и небольшой собственный дрейф.

Веса 70/20/10 — это шанс, чей голос решает шаг, а не доли одного балла.
Иначе 70% текущего настроения всегда побеждали бы 20% и 10%, и настроение
никогда бы не сдвигалось. Шаг — только к соседнему настроению, поэтому
день не перескакивает из уюта в ярость. Противоречие с внешним фоном
допустимо: система не обязана радоваться солнцу.
"""

from __future__ import annotations

import logging
import random
from collections import deque
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.db import get_db
from app.logging_setup import log_event
from app.models import CharacterTrait, Memory, MoodSnapshot, Post
from app.models.constants import TRAIT_NAMES, utcnow

logger = logging.getLogger(__name__)

DEFAULT_MOOD = "coziness"
DEFAULT_INTENSITY = 0.5
WEIGHT_INTERNAL = 0.70
WEIGHT_METRICS = 0.20
WEIGHT_RANDOM = 0.10

# Соседи по кругу. Дрейф и толчок метрик двигают настроение только по ребру.
NEIGHBORS: dict[str, tuple[str, ...]] = {
    "joy": ("inspiration", "coziness"),
    "inspiration": ("joy", "anger"),
    "coziness": ("joy", "nostalgia", "apathy"),
    "nostalgia": ("coziness", "sadness"),
    "sadness": ("nostalgia", "anxiety", "apathy"),
    "anxiety": ("sadness", "anger"),
    "anger": ("anxiety", "inspiration"),
    "apathy": ("sadness", "coziness"),
}

# К чему черты медленно тянутся, пока держится это настроение. 0.5 — середина шкалы.
TRAIT_TARGET: dict[str, dict[str, float]] = {
    "joy": {"optimism": 0.85, "reflectiveness": 0.35, "irony": 0.25},
    "sadness": {"optimism": 0.25, "reflectiveness": 0.80, "irony": 0.30},
    "anxiety": {"optimism": 0.30, "reflectiveness": 0.70, "irony": 0.20},
    "coziness": {"optimism": 0.70, "reflectiveness": 0.55, "irony": 0.20},
    "anger": {"optimism": 0.35, "reflectiveness": 0.40, "irony": 0.75},
    "inspiration": {"optimism": 0.80, "reflectiveness": 0.65, "irony": 0.35},
    "apathy": {"optimism": 0.30, "reflectiveness": 0.25, "irony": 0.55},
    "nostalgia": {"optimism": 0.45, "reflectiveness": 0.85, "irony": 0.40},
}


class InternalState:
    """Читает и обновляет настроение, черты и короткую память."""

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._ensure_traits()

    def get_current_mood(self) -> dict:
        with get_db() as db:
            row = db.scalar(select(MoodSnapshot).order_by(MoodSnapshot.timestamp.desc(), MoodSnapshot.id.desc()))
        if row is None:
            return {
                "mood": DEFAULT_MOOD,
                "intensity": DEFAULT_INTENSITY,
                "source": "internal",
                "timestamp": None,
                "context": {},
            }
        return _mood_dict(row)

    def get_character_traits(self) -> dict[str, float]:
        with get_db() as db:
            rows = db.scalars(select(CharacterTrait)).all()
        values = {row.trait_name: row.value for row in rows}
        return {name: float(values.get(name, 0.5)) for name in TRAIT_NAMES}

    def get_recent_memory(self, n: int = 5) -> list[dict]:
        with get_db() as db:
            rows = db.scalars(select(Memory).order_by(Memory.created_at.desc(), Memory.id.desc()).limit(n)).all()
        return [_memory_dict(row) for row in reversed(rows)]

    def get_mood_timeline(self, days: int = 7) -> list[dict]:
        since = datetime.now(timezone.utc) - timedelta(days=days)
        with get_db() as db:
            rows = db.scalars(
                select(MoodSnapshot)
                .where(MoodSnapshot.timestamp >= since)
                .order_by(MoodSnapshot.timestamp, MoodSnapshot.id)
            ).all()
        return [_mood_dict(row) for row in rows]

    def get_state_for_prompt(self) -> dict:
        return {
            "mood": self.get_current_mood(),
            "traits": self.get_character_traits(),
            "recent_memory": self.get_recent_memory(3),
            "mood_last_7_days": self.get_mood_timeline(7),
        }

    def update_after_post(self, post_id: int | None, metrics: dict | None) -> None:
        metrics = metrics if isinstance(metrics, dict) else {}
        has_metrics = bool(metrics)
        current = self.get_current_mood()
        traits = self.get_character_traits()
        mood_name = current["mood"] if current["mood"] in NEIGHBORS else DEFAULT_MOOD
        intensity = float(current["intensity"])

        roll = self._rng.random()
        if has_metrics:
            weights = {"internal": WEIGHT_INTERNAL, "metrics": WEIGHT_METRICS, "random": WEIGHT_RANDOM}
            if roll < WEIGHT_INTERNAL:
                branch = "internal"
                new_mood = mood_name
            elif roll < WEIGHT_INTERNAL + WEIGHT_METRICS:
                branch = "metrics"
                new_mood = step_toward(mood_name, metrics_target(metrics))
            else:
                branch = "random"
                new_mood = self._rng.choice(NEIGHBORS[mood_name])
            heat = metrics_heat(metrics)
            noise = self._rng.uniform(0.25, 0.85)
            new_intensity = WEIGHT_INTERNAL * intensity + WEIGHT_METRICS * heat + WEIGHT_RANDOM * noise
        else:
            weights = {"internal": WEIGHT_INTERNAL + WEIGHT_METRICS, "metrics": 0.0, "random": WEIGHT_RANDOM}
            if roll < weights["internal"]:
                branch = "internal"
                new_mood = mood_name
            else:
                branch = "random"
                new_mood = self._rng.choice(NEIGHBORS[mood_name])
            noise = self._rng.uniform(0.25, 0.85)
            new_intensity = weights["internal"] * intensity + WEIGHT_RANDOM * noise

        new_intensity = _clamp(new_intensity)
        audience_mood = metrics_target(metrics) if has_metrics else new_mood
        new_traits = _shift_traits(traits, new_mood, audience_mood, new_intensity, has_metrics)
        source = "mixed" if branch == "metrics" else "internal"
        now = utcnow()
        context = {
            "branch": branch,
            "metrics_target": audience_mood if has_metrics else None,
            "likes": _nonneg(metrics.get("likes")) if has_metrics else None,
            "comments": _nonneg(metrics.get("comments")) if has_metrics else None,
        }
        summary = _memory_summary(new_mood, new_intensity, metrics if has_metrics else None)

        with get_db() as db:
            db.add(
                MoodSnapshot(
                    timestamp=now,
                    mood=new_mood,
                    intensity=new_intensity,
                    source=source,
                    context=context,
                )
            )
            stored = {row.trait_name: row for row in db.scalars(select(CharacterTrait)).all()}
            for name in TRAIT_NAMES:
                row = stored[name]
                row.value = new_traits[name]
                row.updated_at = now
                history = list(row.history or [])
                history.append({"timestamp": now.isoformat(), "value": new_traits[name]})
                row.history = history
                flag_modified(row, "history")
            linked_post_id = _link_post(db, post_id, new_mood, new_intensity, new_traits, metrics if has_metrics else None)
            db.add(
                Memory(
                    post_id=linked_post_id,
                    summary=summary,
                    mood_at_time=new_mood,
                    metrics_snapshot=dict(metrics) if has_metrics else {},
                    created_at=now,
                )
            )

        weights_used = {**weights, "branch": branch}
        log_event(
            logger,
            logging.INFO,
            "internal_state_update",
            "Состояние обновлено после поста",
            mood=new_mood,
            intensity=round(new_intensity, 4),
            traits={name: round(new_traits[name], 4) for name in TRAIT_NAMES},
            weights_used=weights_used,
        )

    def _ensure_traits(self) -> None:
        now = utcnow()
        with get_db() as db:
            existing = {row.trait_name for row in db.scalars(select(CharacterTrait)).all()}
            for name in TRAIT_NAMES:
                if name in existing:
                    continue
                db.add(
                    CharacterTrait(
                        trait_name=name,
                        value=0.5,
                        updated_at=now,
                        history=[{"timestamp": now.isoformat(), "value": 0.5}],
                    )
                )


def step_toward(current: str, target: str) -> str:
    """Один шаг по графу настроений в сторону цели. Дальняя цель не телепортирует."""
    if current == target or current not in NEIGHBORS:
        return current
    if target in NEIGHBORS[current]:
        return target
    parent: dict[str, str] = {}
    seen = {current}
    queue: deque[str] = deque([current])
    while queue:
        node = queue.popleft()
        for nxt in NEIGHBORS[node]:
            if nxt in seen:
                continue
            seen.add(nxt)
            parent[nxt] = node
            if nxt == target:
                step = nxt
                while parent[step] != current:
                    step = parent[step]
                return step
            queue.append(nxt)
    return current


def metrics_heat(metrics: dict) -> float:
    """0..1. Комментарий весит как два лайка: это более дорогой сигнал."""
    raw = _nonneg(metrics.get("likes")) + 2.0 * _nonneg(metrics.get("comments"))
    return raw / (raw + 10.0)


def metrics_target(metrics: dict) -> str:
    heat = metrics_heat(metrics)
    if heat >= 0.55:
        return "joy"
    if heat <= 0.25:
        return "apathy"
    return "nostalgia"


def _shift_traits(
    traits: dict[str, float],
    mood: str,
    audience_mood: str,
    intensity: float,
    has_metrics: bool,
) -> dict[str, float]:
    step = 0.02 + 0.03 * _clamp(intensity)
    mood_target = TRAIT_TARGET[mood]
    audience_target = TRAIT_TARGET[audience_mood]
    updated: dict[str, float] = {}
    for name in TRAIT_NAMES:
        if has_metrics:
            desired = 0.80 * mood_target[name] + 0.20 * audience_target[name]
        else:
            desired = mood_target[name]
        value = float(traits.get(name, 0.5))
        delta = desired - value
        if delta > 0:
            value += min(step, delta)
        elif delta < 0:
            value -= min(step, -delta)
        updated[name] = round(_clamp(value), 4)
    return updated


def _link_post(db, post_id: int | None, mood: str, intensity: float, traits: dict[str, float], metrics: dict | None) -> int | None:
    if post_id is None:
        return None
    post = db.get(Post, post_id)
    if post is None:
        return None
    post.mood = mood
    post.metrics = dict(metrics or {})
    post.internal_state_after = {
        "mood": mood,
        "intensity": round(intensity, 4),
        "traits": traits,
    }
    return post.id


def _memory_summary(mood: str, intensity: float, metrics: dict | None) -> str:
    if not metrics:
        return f"Настроение {mood}, интенсивность {intensity:.2f}. Внешней реакции не было."
    likes = int(_nonneg(metrics.get("likes")))
    comments = int(_nonneg(metrics.get("comments")))
    return f"Настроение {mood}, интенсивность {intensity:.2f}. Реакция: лайки {likes}, комментарии {comments}."


def _mood_dict(row: MoodSnapshot) -> dict:
    return {
        "mood": row.mood,
        "intensity": row.intensity,
        "source": row.source,
        "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        "context": row.context or {},
    }


def _memory_dict(row: Memory) -> dict:
    return {
        "id": row.id,
        "post_id": row.post_id,
        "summary": row.summary,
        "mood_at_time": row.mood_at_time,
        "metrics_snapshot": row.metrics_snapshot or {},
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _nonneg(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if value > 0 else 0.0


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))
