"""Иллюстрация к текстовому посту. Дашборды этот модуль не вызывают.

Сцену пишет куратор. Стиль дописывается из config.jsonc, чтобы его можно было
править без кода. В лог попадает длина промта, не сам текст и не base64.
"""

from __future__ import annotations

import base64
import logging
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import httpx
import json5
from PIL import Image

from app.config import BACKEND_ROOT, settings
from app.logging_setup import log_event

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_CONFIG = Path(__file__).with_name("config.jsonc")
_DIR = BACKEND_ROOT / "data" / "illustrations"
_ATTEMPTS = 2
_RETRYABLE = {429, 500, 502, 503, 504}


class ImageGenerationError(Exception):
    """Ошибку можно показать без промта и без ключа."""


class _Retryable(ImageGenerationError):
    pass


class ImageGenerator:
    def __init__(self) -> None:
        self.config = json5.loads(_CONFIG.read_text(encoding="utf-8"))
        override = settings.image_model.strip()
        if override:
            self.config["model"] = override
        self.api_key = (settings.proxyapi_key or settings.proxyapi_api_key).strip()
        self.base_url = settings.proxyapi_base_url.rstrip("/")
        self.last_model = str(self.config.get("model") or "")

    def generate(self, prompt: str) -> str:
        """Сцена плюс стиль. Возвращает путь к PNG."""
        scene = (prompt or "").strip()
        if not scene:
            raise ImageGenerationError("пустая сцена")
        if not self.api_key:
            raise ImageGenerationError("не задан PROXYAPI_KEY")
        final = _compose(scene, str(self.config.get("style_suffix") or ""), str(self.config.get("negative_prompt") or ""))
        models = [str(self.config.get("model") or "").strip(), str(self.config.get("fallback_model") or "").strip()]
        started = time.perf_counter()
        last_error = "картинка не собрана"
        seen: set[str] = set()
        for model in models:
            if not model or model in seen:
                continue
            seen.add(model)
            for _attempt in range(1, _ATTEMPTS + 1):
                try:
                    raw = self._call(model, final)
                    path = _save_png(raw)
                except _Retryable as exc:
                    last_error = _safe(str(exc), self.api_key, scene)
                    continue
                except ImageGenerationError as exc:
                    last_error = _safe(str(exc), self.api_key, scene)
                    break
                self.last_model = model
                self._log(len(final), str(path), model, started, True, "")
                return str(path)
        self._log(len(final), "", models[0], started, False, last_error)
        raise ImageGenerationError(last_error)

    def _call(self, model: str, prompt: str) -> bytes:
        quality = str(self.config.get("quality") or "").strip()
        negative = str(self.config.get("negative_prompt") or "").strip()
        variants = [(True, True), (False, True), (False, False)]
        last = "ProxyAPI не ответил"
        for with_quality, with_negative in variants:
            body = {
                "model": model,
                "prompt": prompt,
                "size": str(self.config.get("size") or "1024x1024"),
                "n": 1,
                "response_format": "b64_json",
            }
            if with_quality and quality:
                body["quality"] = quality
            if with_negative and negative:
                body["negative_prompt"] = negative
            try:
                return self._post(body)
            except ImageGenerationError as exc:
                last = str(exc)
                if "400" not in last:
                    raise
        raise ImageGenerationError(last)

    def _post(self, body: dict) -> bytes:
        try:
            response = httpx.post(
                f"{self.base_url}/images/generations",
                json=body,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=httpx.Timeout(120.0, connect=15.0),
            )
        except httpx.TimeoutException as exc:
            raise _Retryable("таймаут генерации картинки") from exc
        except httpx.TransportError as exc:
            raise _Retryable("нет соединения с ProxyAPI") from exc
        if response.status_code in _RETRYABLE:
            raise _Retryable(f"HTTP {response.status_code}")
        if response.status_code == 400:
            raise ImageGenerationError(f"HTTP 400: {_error_message(response)[:180]}")
        if response.status_code != 200:
            raise ImageGenerationError(f"HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise _Retryable("ProxyAPI вернул не JSON") from exc
        return _image_bytes(payload)

    def _log(self, prompt_length: int, path: str, model: str, started: float, success: bool, error: str) -> None:
        log_event(
            logger,
            logging.INFO if success else logging.ERROR,
            "image_generated",
            "Иллюстрация к посту",
            prompt_length=prompt_length,
            path=path or None,
            model=model,
            latency=int((time.perf_counter() - started) * 1000),
            success=success,
            error=error or None,
        )


def _compose(scene: str, style: str, negative: str) -> str:
    parts = [scene.strip(), style.strip()]
    if negative.strip():
        parts.append(f"Avoid: {negative.strip()}")
    return " ".join(part for part in parts if part)


def _image_bytes(payload: object) -> bytes:
    if not isinstance(payload, dict):
        raise ImageGenerationError("в ответе нет картинки")
    data = payload.get("data")
    first = data[0] if isinstance(data, list) and data else {}
    if not isinstance(first, dict):
        raise ImageGenerationError("в ответе нет картинки")
    encoded = first.get("b64_json")
    if isinstance(encoded, str) and encoded:
        try:
            return base64.b64decode(encoded)
        except ValueError as exc:
            raise ImageGenerationError("битая base64 картинки") from exc
    url = first.get("url")
    if isinstance(url, str) and url.startswith("https://"):
        try:
            response = httpx.get(url, timeout=httpx.Timeout(60.0, connect=10.0))
        except httpx.HTTPError as exc:
            raise _Retryable("не скачалась картинка по ссылке") from exc
        if response.status_code != 200 or not response.content:
            raise _Retryable(f"HTTP {response.status_code} при скачивании картинки")
        return response.content
    raise ImageGenerationError("в ответе нет b64_json")


def _save_png(raw: bytes) -> Path:
    _DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    path = _DIR / f"{stamp}.png"
    try:
        image = Image.open(BytesIO(raw))
        image.save(path, format="PNG")
    except Exception as exc:
        raise ImageGenerationError("ответ не удалось сохранить как PNG") from exc
    return path


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or "")
    return ""


def _safe(text: str, secret: str, scene: str) -> str:
    cleaned = " ".join(text.split())
    if secret:
        cleaned = cleaned.replace(secret, "***")
    if scene:
        cleaned = cleaned.replace(scene, "***")
    return cleaned[:200]
