"""Устойчивые черты. Меняются медленно, история значений лежит в JSON."""

from datetime import datetime

from sqlalchemy import DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db import Base
from app.models.constants import utcnow


class CharacterTrait(Base):
    __tablename__ = "character_traits"

    id: Mapped[int] = mapped_column(primary_key=True)
    trait_name: Mapped[str] = mapped_column(String(64), unique=True)
    value: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    history: Mapped[list] = mapped_column(JSON, default=list)

    def __repr__(self) -> str:
        return f"CharacterTrait(name={self.trait_name!r}, value={self.value})"
