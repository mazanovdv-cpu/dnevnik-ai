"""Закрытые наборы, общие для таблиц и внутренней жизни."""

from datetime import datetime, timezone

MOODS = (
    "joy",
    "sadness",
    "anxiety",
    "coziness",
    "anger",
    "inspiration",
    "apathy",
    "nostalgia",
)

TRAIT_NAMES = ("optimism", "reflectiveness", "irony")

POST_FORMATS = ("poem", "prose", "sketch")
VERIFICATION_STATUSES = ("pending", "approved", "rejected", "timeout", "publish_failed")
MOOD_SOURCES = ("external", "internal", "mixed")
SENTIMENTS = ("positive", "negative", "neutral")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
