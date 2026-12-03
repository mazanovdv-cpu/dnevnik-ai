"""Удаляет файл SQLite и собирает пустую схему. Живые посты при этом пропадают."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.db import init_db, resolve_database_url  # noqa: E402


def _sqlite_path() -> Path | None:
    url = resolve_database_url(settings.database_url)
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        return None
    raw = url[len(prefix) :]
    if raw in {":memory:", ""}:
        return None
    return Path(raw)


def main() -> int:
    path = _sqlite_path()
    if path is None:
        print("DATABASE_URL не указывает на файл SQLite", file=sys.stderr)
        return 1
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{path}{suffix}") if suffix else path
        if candidate.exists():
            candidate.unlink()
    init_db()
    print("БД очищена")
    return 0


if __name__ == "__main__":
    sys.exit(main())
