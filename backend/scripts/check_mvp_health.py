"""Проверка живого MVP: /health, SQLite, планировщик в логе, пробный вызов VK.

Токены в вывод не попадают. Код ошибки VK печатается числом.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import httpx

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.db import get_db, resolve_database_url  # noqa: E402
from app.models.post import Post  # noqa: E402

_NEEDED_JOBS = ("daily_post", "collect_metrics", "publish_approved_posts", "weekly_dashboard")


def _health() -> bool:
    for url in ("http://127.0.0.1:8000/health", f"http://127.0.0.1:{settings.port}/health"):
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                body = response.read().decode("utf-8", errors="replace")
                ok = response.status == 200 and '"ok"' in body
                print(f"health {url} {response.status} {'ok' if ok else body[:80]}")
                if ok:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            print(f"health {url} нет ответа")
    return False


def _database() -> bool:
    url = resolve_database_url(settings.database_url)
    try:
        with get_db() as session:
            count = session.query(Post).count()
        print(f"database ok posts={count} url={url}")
        return True
    except Exception as exc:
        print(f"database error {type(exc).__name__}")
        return False


def _scheduler() -> bool:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    if not path.exists():
        print(f"scheduler log missing {path}")
        return False
    jobs: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event_type") != "scheduler_started":
            continue
        payload = event.get("payload") or {}
        found = payload.get("jobs")
        if isinstance(found, list):
            jobs = [str(item) for item in found]
    if not jobs:
        print("scheduler в логе не найден")
        return False
    missing = [name for name in _NEEDED_JOBS if name not in jobs]
    print(f"scheduler jobs={','.join(jobs)}")
    if missing:
        print("scheduler missing " + ",".join(missing))
        return False
    return True


def _vk(token: str, method: str, params: dict) -> int | None:
    if not token.strip():
        return None
    try:
        response = httpx.post(
            f"https://api.vk.com/method/{method}",
            data={"access_token": token.strip(), "v": "5.199", **params},
            timeout=20,
        )
        body = response.json()
    except (httpx.HTTPError, ValueError):
        print(f"{method} нет ответа")
        return -1
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        code = error.get("error_code")
        print(f"{method} error {code}")
        return int(code) if isinstance(code, int) else -1
    print(f"{method} ok")
    return 0


def main() -> int:
    health_ok = _health()
    db_ok = _database()
    scheduler_ok = _scheduler()
    group = (settings.vk_group_id or "").strip()
    community = _vk(
        settings.vk_token or settings.vk_community_token,
        "groups.getById",
        {"group_ids": group},
    )
    user = _vk(settings.vk_user_token, "users.get", {})
    if not (settings.vk_user_token or "").strip():
        print("users.get token empty")
    ready = health_ok and db_ok and scheduler_ok and community == 0
    print("mvp " + ("ok" if ready else "not_ready") + f" user_token={user}")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
