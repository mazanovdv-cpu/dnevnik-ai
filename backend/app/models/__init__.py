"""Таблицы SQLite. Импорт пакета регистрирует модели в Base.metadata."""

from app.models.character import CharacterTrait
from app.models.comment import Comment
from app.models.constants import MOODS, TRAIT_NAMES
from app.models.memory import Memory
from app.models.mood import MoodSnapshot
from app.models.post import Post

__all__ = [
    "MOODS",
    "TRAIT_NAMES",
    "CharacterTrait",
    "Comment",
    "Memory",
    "MoodSnapshot",
    "Post",
]
