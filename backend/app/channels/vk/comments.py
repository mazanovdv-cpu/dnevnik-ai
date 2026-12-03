"""Чтение лайков и комментариев стены. Ошибка доступа не роняет сбор."""

from __future__ import annotations

import logging

import httpx

from app.config import settings
from app.logging_setup import log_event

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_API = "https://api.vk.com/method/"
_VERSION = "5.199"
_UNAVAILABLE = {5, 15, 27}


class VKComments:
    """Сбор реакций к записи сообщества. owner_id группы передаётся отрицательным."""

    def __init__(self, token: str) -> None:
        self.token = (token or "").strip()
        self.comments_unavailable = False
        self.likes_unavailable = False
        self.last_error_code: int | None = None
        self.last_comment_count = 0

    @classmethod
    def from_settings(cls) -> VKComments:
        token = (settings.vk_user_token or settings.vk_token or settings.vk_community_token).strip()
        return cls(token)

    def fetch_comments(self, post_id: int, owner_id: int) -> list[dict]:
        """Список комментариев без текста. При коде 27, 15 или 5 — пустой список."""
        self.comments_unavailable = False
        self.last_comment_count = 0
        payload, code = self._call(
            "wall.getComments",
            {
                "owner_id": str(_community_owner(owner_id)),
                "post_id": str(post_id),
                "count": "100",
                "extended": "0",
            },
            post_id,
        )
        if payload is None:
            self.comments_unavailable = True
            self.last_error_code = code
            return []
        items = payload.get("items") if isinstance(payload, dict) else None
        count = payload.get("count") if isinstance(payload, dict) else None
        self.last_comment_count = int(count) if isinstance(count, int) else 0
        if not isinstance(items, list):
            return []
        found: list[dict] = []
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("id"), int):
                found.append({"id": item["id"]})
        if not isinstance(count, int):
            self.last_comment_count = len(found)
        return found

    def fetch_likes(self, post_id: int, owner_id: int) -> int:
        """Число лайков. При коде 27, 15 или 5 — 0."""
        self.likes_unavailable = False
        payload, code = self._call(
            "likes.getList",
            {
                "type": "post",
                "owner_id": str(_community_owner(owner_id)),
                "item_id": str(post_id),
                "count": "1",
            },
            post_id,
        )
        if payload is None:
            self.likes_unavailable = True
            self.last_error_code = code
            return 0
        count = payload.get("count") if isinstance(payload, dict) else None
        return int(count) if isinstance(count, int) and count >= 0 else 0

    def _call(self, method: str, params: dict, post_id: int) -> tuple[dict | None, int | None]:
        if not self.token:
            self._unavailable(post_id, None)
            return None, None
        try:
            response = httpx.post(
                f"{_API}{method}",
                data={"access_token": self.token, "v": _VERSION, **params},
                timeout=httpx.Timeout(20.0, connect=10.0),
            )
        except httpx.HTTPError:
            self._unavailable(post_id, None)
            return None, None
        if response.status_code != 200:
            self._unavailable(post_id, None)
            return None, None
        try:
            body = response.json()
        except ValueError:
            self._unavailable(post_id, None)
            return None, None
        if not isinstance(body, dict):
            self._unavailable(post_id, None)
            return None, None
        error = body.get("error")
        if isinstance(error, dict):
            code = error.get("error_code")
            number = int(code) if isinstance(code, int) else None
            if number in _UNAVAILABLE:
                self._unavailable(post_id, number)
            else:
                log_event(
                    logger,
                    logging.ERROR,
                    "vk_comments_failed",
                    "VK не отдал реакции",
                    post_id=post_id,
                    error_code=number,
                )
            return None, number
        payload = body.get("response")
        if not isinstance(payload, dict):
            self._unavailable(post_id, None)
            return None, None
        return payload, None

    def _unavailable(self, post_id: int, error_code: int | None) -> None:
        log_event(
            logger,
            logging.WARNING,
            "vk_comments_unavailable",
            "Реакции записи недоступны",
            post_id=post_id,
            error_code=error_code,
        )


def _community_owner(owner_id: int) -> int:
    return -abs(int(owner_id))
