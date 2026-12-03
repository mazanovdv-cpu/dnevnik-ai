"""Снимок настроения в момент времени."""

from datetime import datetime

from sqlalchemy import DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db import Base
from app.models.constants import utcnow


class MoodSnapshot(Base):
    __tablename__ = "mood_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    mood: Mapped[str] = mapped_column(String(32))
    intensity: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))
    context: Mapped[dict] = mapped_column(JSON, default=dict)

    def __repr__(self) -> str:
        return f"MoodSnapshot(id={self.id}, mood={self.mood!r}, intensity={self.intensity})"
