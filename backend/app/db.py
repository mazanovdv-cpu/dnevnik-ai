"""Синхронный SQLite. Async здесь ничего не ускоряет: один файл, низкая нагрузка."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import BACKEND_ROOT, settings


class Base(DeclarativeBase):
    pass


def resolve_database_url(url: str) -> str:
    """Относительный sqlite-путь считается от каталога backend, не от cwd."""
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return url
    raw = url[len(prefix) :]
    if raw in {":memory:", ""}:
        return url
    path = Path(raw)
    if not path.is_absolute():
        path = (BACKEND_ROOT / raw.removeprefix("./")).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return prefix + path.as_posix()


def _sqlite_connect_args(url: str) -> dict[str, object]:
    if url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


DATABASE_URL = resolve_database_url(settings.database_url)
engine = create_engine(DATABASE_URL, connect_args=_sqlite_connect_args(DATABASE_URL))
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection: object, _record: object) -> None:
    if not DATABASE_URL.startswith("sqlite"):
        return
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def init_db() -> None:
    """Создаёт недостающие таблицы. Повторный вызов существующую базу не трогает."""
    import app.models  # noqa: F401

    Base.metadata.create_all(engine)


@contextmanager
def get_db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
