"""Публикация на стену тестовой группы.

httpx, а не пакет vk-api: вызовов мало, токен уходит в теле запроса и не
попадает в журнал. Обычный пост — текст. Дашборд добавляет PNG.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from app.config import settings
from app.db import get_db
from app.i18n.labels import passport_model_lines, translate_context, translate_format, translate_mood
from app.logging_setup import log_event
from app.models.constants import utcnow
from app.models.post import Post

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_API = "https://api.vk.com/method/"
_VERSION = "5.199"
_ATTEMPTS = 3
_RETRYABLE_VK = {1, 6, 9, 10}
_MAX_PUBLISH_ATTEMPTS = 3


class VKPublishError(Exception):
    """Ошибку можно показать без текста поста и без токена."""


class _Retryable(VKPublishError):
    pass


class VKPublisher:
    def __init__(self, token: str, group_id: str) -> None:
        self.token = (token or "").strip()
        self.group_id = (group_id or "").strip()

    @classmethod
    def from_settings(cls) -> VKPublisher:
        token = settings.vk_token or settings.vk_community_token
        return cls(token, settings.vk_group_id)

    def publish(self, text: str, passport: dict, *, db_post_id: int | None = None) -> dict:
        """Текст и компактный паспорт. Возвращает id записи ВК и ссылку на неё."""
        started = time.perf_counter()
        if not self.token or not self.group_id:
            error = "не задан VK_TOKEN или VK_GROUP_ID"
            self._log(db_post_id, None, started, False, error)
            raise VKPublishError(error)
        message = build_wall_message(text, passport)
        owner_id = _owner_id(self.group_id)
        last_error = "VK не ответил"
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                vk_post_id = self._post_once(owner_id, message)
            except _Retryable as exc:
                last_error = _short(exc)
                if attempt < _ATTEMPTS:
                    time.sleep(0.5 * attempt)
                    continue
                break
            except VKPublishError as exc:
                self._log(db_post_id, None, started, False, _short(exc))
                raise
            url = f"https://vk.com/wall{owner_id}_{vk_post_id}"
            self._log(db_post_id, vk_post_id, started, True, "")
            return {"post_id": vk_post_id, "url": url}
        self._log(db_post_id, None, started, False, last_error)
        raise VKPublishError(last_error)

    def _post_once(self, owner_id: int, message: str) -> int:
        try:
            response = httpx.post(
                f"{_API}wall.post",
                data={
                    "access_token": self.token,
                    "v": _VERSION,
                    "owner_id": str(owner_id),
                    "from_group": "1",
                    "message": message,
                },
                timeout=httpx.Timeout(20.0, connect=10.0),
            )
        except httpx.TimeoutException as exc:
            raise _Retryable("таймаут VK") from exc
        except httpx.TransportError as exc:
            raise _Retryable("нет соединения с VK") from exc
        if response.status_code in {429, 500, 502, 503, 504}:
            raise _Retryable(f"HTTP {response.status_code}")
        if response.status_code != 200:
            raise VKPublishError(f"HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise _Retryable("VK вернул не JSON") from exc
        if not isinstance(payload, dict):
            raise _Retryable("VK вернул не объект")
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("error_code")
            message = str(error.get("error_msg") or "ошибка VK")[:200]
            text = f"VK {code}: {message}"
            if code in _RETRYABLE_VK:
                raise _Retryable(text)
            raise VKPublishError(text)
        body = payload.get("response")
        if not isinstance(body, dict) or not isinstance(body.get("post_id"), int):
            raise VKPublishError("в ответе VK нет post_id")
        return body["post_id"]

    def _log(
        self,
        db_post_id: int | None,
        vk_post_id: int | None,
        started: float,
        success: bool,
        error: str,
    ) -> None:
        log_event(
            logger,
            logging.INFO if success else logging.ERROR,
            "vk_publish",
            "Запрос wall.post",
            post_id=db_post_id,
            vk_post_id=vk_post_id,
            latency=int((time.perf_counter() - started) * 1000),
            success=success,
            error=error or None,
        )

    def publish_with_images(self, text: str, image_paths: list[str]) -> dict:
        """Текст и PNG на стену. Возвращает id записи и ссылку."""
        started = time.perf_counter()
        images = [Path(item) for item in image_paths]
        if not self.token or not self.group_id:
            error = "не задан VK_TOKEN или VK_GROUP_ID"
            self._log_images(None, started, False, error, len(images))
            raise VKPublishError(error)
        try:
            attachments = [self._upload_wall_photo(path) for path in images]
            owner_id = _owner_id(self.group_id)
            body = self._vk(
                "wall.post",
                {
                    "owner_id": str(owner_id),
                    "from_group": "1",
                    "message": text or "",
                    "attachments": ",".join(attachments),
                },
            )
        except VKPublishError as exc:
            self._log_images(None, started, False, _short(exc), len(images))
            raise
        if not isinstance(body, dict) or not isinstance(body.get("post_id"), int):
            error = "в ответе VK нет post_id"
            self._log_images(None, started, False, error, len(images))
            raise VKPublishError(error)
        vk_post_id = body["post_id"]
        url = f"https://vk.com/wall{owner_id}_{vk_post_id}"
        self._log_images(vk_post_id, started, True, "", len(images))
        return {"post_id": vk_post_id, "url": url}

    def publish_with_illustration(self, text: str, passport: dict, image_path: str) -> dict:
        """Текст, паспорт и одна иллюстрация. Фото грузит только VK_USER_TOKEN.

        Если загрузка фото не удалась, на стену уходит текст без картинки.
        """
        user_token = settings.vk_user_token.strip()
        path = Path(image_path or "")
        if not user_token or not path.is_file():
            reason = "нет VK_USER_TOKEN" if not user_token else "нет файла иллюстрации"
            self._log_illustration_failed(reason)
            return self.publish(text, passport)
        try:
            attachment = self._upload_wall_photo(path, token=user_token)
        except VKPublishError as exc:
            self._log_illustration_failed(_short(exc))
            return self.publish(text, passport)
        message = build_wall_message(text, passport)
        owner_id = _owner_id(self.group_id)
        try:
            body = self._vk(
                "wall.post",
                {
                    "owner_id": str(owner_id),
                    "from_group": "1",
                    "message": message,
                    "attachments": attachment,
                },
            )
        except VKPublishError as exc:
            self._log_illustration_failed(_short(exc))
            return self.publish(text, passport)
        if not isinstance(body, dict) or not isinstance(body.get("post_id"), int):
            self._log_illustration_failed("в ответе VK нет post_id")
            return self.publish(text, passport)
        vk_post_id = body["post_id"]
        url = f"https://vk.com/wall{owner_id}_{vk_post_id}"
        log_event(
            logger,
            logging.INFO,
            "vk_publish_illustration",
            "Пост с иллюстрацией опубликован",
            vk_post_id=vk_post_id,
            url=url,
            text_length=len(text or ""),
        )
        return {"post_id": vk_post_id, "url": url}

    def _log_illustration_failed(self, error: str) -> None:
        log_event(
            logger,
            logging.ERROR,
            "vk_illustration_failed",
            "Иллюстрация не прикрепилась, уходит текст",
            error=error[:200],
        )

    def _upload_wall_photo(self, path: Path, *, token: str | None = None) -> str:
        if not path.is_file():
            raise VKPublishError(f"нет файла графика: {path.name}")
        photo_token = (token or settings.vk_user_token or "").strip() or self.token
        uploaded = None
        last_error = "загрузка фото не удалась"
        for attempt in range(1, _ATTEMPTS + 1):
            server = self._vk(
                "photos.getWallUploadServer",
                {"group_id": str(_group_positive(self.group_id))},
                token=photo_token,
            )
            upload_url = server.get("upload_url") if isinstance(server, dict) else None
            if not isinstance(upload_url, str) or not upload_url.startswith("https://"):
                raise VKPublishError("VK не выдал адрес загрузки фото")
            try:
                uploaded = _upload_file(upload_url, path)
                break
            except _Retryable as exc:
                last_error = _short(exc)
                if attempt < _ATTEMPTS:
                    time.sleep(attempt)
                    continue
                raise VKPublishError(last_error) from exc
        if uploaded is None:
            raise VKPublishError(last_error)
        saved = self._vk(
            "photos.saveWallPhoto",
            {
                "group_id": str(_group_positive(self.group_id)),
                "photo": str(uploaded.get("photo") or ""),
                "server": str(uploaded.get("server") or ""),
                "hash": str(uploaded.get("hash") or ""),
            },
            token=photo_token,
        )
        photo = saved[0] if isinstance(saved, list) and saved else saved
        if not isinstance(photo, dict) or not isinstance(photo.get("id"), int):
            raise VKPublishError("VK не сохранил фото")
        return f"photo{photo.get('owner_id')}_{photo['id']}"

    def _vk(self, method: str, params: dict, *, token: str | None = None) -> object:
        last_error = "VK не ответил"
        used = token or self.token
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                return _vk_once(method, used, params)
            except _Retryable as exc:
                last_error = _short(exc)
                if attempt < _ATTEMPTS:
                    time.sleep(0.5 * attempt)
                    continue
                break
            except VKPublishError:
                raise
        raise VKPublishError(last_error)

    def _log_images(
        self,
        vk_post_id: int | None,
        started: float,
        success: bool,
        error: str,
        image_count: int,
    ) -> None:
        log_event(
            logger,
            logging.INFO if success else logging.ERROR,
            "vk_publish_with_images",
            "Запрос wall.post с картинками",
            vk_post_id=vk_post_id,
            image_count=image_count,
            latency=int((time.perf_counter() - started) * 1000),
            success=success,
            error=error or None,
        )


def publish_approved_posts(publisher: VKPublisher | None = None) -> dict:
    """Берёт approved без published_at. Чужие статусы не трогает.

    После трёх неудач пост становится publish_failed и больше не выбирается.
    """
    client = publisher or VKPublisher.from_settings()
    with get_db() as session:
        pending_ids = [
            row.id
            for row in session.query(Post)
            .filter(Post.verification_status == "approved", Post.published_at.is_(None))
            .all()
        ]
    published: list[int] = []
    failed: list[int] = []
    for post_id in pending_ids:
        if _publish_one(post_id, client):
            published.append(post_id)
        else:
            failed.append(post_id)
    return {"published": published, "failed": failed}


def build_wall_message(text: str, passport: dict) -> str:
    meta = passport if isinstance(passport, dict) else {}
    lines = [f"{name}: {value}" for name, value in passport_model_lines(meta)]
    lines.extend(
        [
            f"Форма творчества: {translate_format(meta.get('format') or '')}",
            f"Настроение: {translate_mood(meta.get('mood') or '')}",
            f"Повод: {translate_context(meta.get('external_context'))}",
        ]
    )
    footer = "\n".join(lines)
    return f"{(text or '').rstrip()}\n\n—\n{footer}"


def _publish_one(post_id: int, publisher: VKPublisher) -> bool:
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None or post.verification_status != "approved" or post.published_at is not None:
            return False
        text = post.text or ""
        passport = dict(post.passport or {})
        length = len(text)
        image_path = str(passport.get("image_path") or "")
    try:
        if image_path:
            result = publisher.publish_with_illustration(text, passport, image_path)
        else:
            result = publisher.publish(text, passport, db_post_id=post_id)
    except VKPublishError as exc:
        _mark_failure(post_id, _short(exc), length)
        return False
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None:
            return False
        post.published_at = utcnow()
        post.published = True
        post.vk_post_id = int(result["post_id"])
    log_event(
        logger,
        logging.INFO,
        "post_published",
        "Пост опубликован в тестовой группе",
        post_id=post_id,
        vk_post_id=result["post_id"],
        url=result["url"],
        text_length=length,
    )
    return True


def _mark_failure(post_id: int, error: str, length: int) -> None:
    attempts = 0
    status = "approved"
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is None or post.verification_status != "approved":
            return
        post.publish_attempts = (post.publish_attempts or 0) + 1
        attempts = post.publish_attempts
        if attempts >= _MAX_PUBLISH_ATTEMPTS:
            post.verification_status = "publish_failed"
            post.rejected_reason = "publish_failed"
        status = post.verification_status
    log_event(
        logger,
        logging.ERROR,
        "vk_publish_error",
        "Публикация не удалась",
        post_id=post_id,
        text_length=length,
        publish_attempts=attempts,
        status=status,
        error=error,
    )


def _owner_id(group_id: str) -> int:
    number = _group_positive(group_id)
    return -number


def _group_positive(group_id: str) -> int:
    return abs(int(group_id.strip()))


def _vk_once(method: str, token: str, params: dict) -> object:
    try:
        response = httpx.post(
            f"{_API}{method}",
            data={"access_token": token, "v": _VERSION, **params},
            timeout=httpx.Timeout(20.0, connect=10.0),
        )
    except httpx.TimeoutException as exc:
        raise _Retryable("таймаут VK") from exc
    except httpx.TransportError as exc:
        raise _Retryable("нет соединения с VK") from exc
    return _parse_vk(response, method)


def _upload_file(upload_url: str, path: Path) -> dict:
    last_error = "загрузка фото не удалась"
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            with path.open("rb") as handle:
                response = httpx.post(
                    upload_url,
                    files={"photo": (path.name, handle, "image/png")},
                    headers={"User-Agent": "dnevnik-ai"},
                    timeout=httpx.Timeout(30.0, connect=10.0),
                )
        except httpx.TimeoutException as exc:
            last_error = "таймаут загрузки фото"
            if attempt < _ATTEMPTS:
                time.sleep(0.5 * attempt)
                continue
            raise _Retryable(last_error) from exc
        except httpx.TransportError as exc:
            last_error = "нет соединения при загрузке фото"
            if attempt < _ATTEMPTS:
                time.sleep(0.5 * attempt)
                continue
            raise _Retryable(last_error) from exc
        if response.status_code in {429, 500, 502, 503, 504}:
            last_error = f"HTTP {response.status_code}"
            if attempt < _ATTEMPTS:
                time.sleep(0.5 * attempt)
                continue
            raise _Retryable(last_error)
        if response.status_code != 200:
            raise VKPublishError(f"HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            last_error = "загрузка фото вернула не JSON"
            if attempt < _ATTEMPTS:
                time.sleep(0.5 * attempt)
                continue
            raise _Retryable(last_error) from exc
        if not isinstance(payload, dict) or not payload.get("photo"):
            last_error = "загрузка фото не вернула photo"
            if attempt < _ATTEMPTS:
                time.sleep(0.5 * attempt)
                continue
            raise _Retryable(last_error)
        return payload
    raise VKPublishError(last_error)


def _parse_vk(response: httpx.Response, method: str) -> object:
    if response.status_code in {429, 500, 502, 503, 504}:
        raise _Retryable(f"HTTP {response.status_code}")
    if response.status_code != 200:
        raise VKPublishError(f"HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise _Retryable("VK вернул не JSON") from exc
    if not isinstance(payload, dict):
        raise _Retryable("VK вернул не объект")
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("error_code")
        message = str(error.get("error_msg") or "ошибка VK")[:200]
        if code == 27 and method.startswith("photos."):
            raise VKPublishError(
                "VK 27: загрузка фото на стену недоступна ключу сообщества. "
                "Для картинок дашборда нужен ключ пользователя-администратора в VK_USER_TOKEN."
            )
        text = f"VK {code}: {message}"
        if code in _RETRYABLE_VK:
            raise _Retryable(text)
        raise VKPublishError(text)
    if "response" not in payload:
        raise VKPublishError("в ответе VK нет response")
    return payload["response"]


def _short(exc: Exception) -> str:
    return " ".join(str(exc).split())[:200]
