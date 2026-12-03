"""Клиент chat completions через ProxyAPI.

httpx, а не официальный SDK: запрос — один POST /chat/completions,
таймаут и повтор задаются здесь, а в лог не попадает тело запроса.
У SDK openai есть base_url, но его внутренние ретраи и отладочные хуки
сложнее удержать от записи промптов.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.config import settings as app_settings
from app.llm_client.models import DEFAULT_MODEL, MODEL_FOR_TASK
from app.logging_setup import log_event

logger = logging.getLogger(__name__)

_MAX_ATTEMPTS = 3
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_REQUEST_FIELDS = {"temperature", "max_tokens", "top_p"}


class LLMClientError(Exception):
    """Ошибка вызова, которую можно показать без трейсбека."""


@dataclass(frozen=True)
class LLMCallStats:
    task: str
    model: str
    latency_ms: int
    tokens_in: int | None
    tokens_out: int | None
    success: bool


class LLMClient:
    """Асинхронный вызов ProxyAPI. Модель берётся из MODEL_FOR_TASK."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = _MAX_ATTEMPTS,
    ) -> None:
        self._settings = settings or app_settings
        self._transport = transport
        self._max_attempts = max_attempts
        self._client: httpx.AsyncClient | None = None
        self.last_call: LLMCallStats | None = None
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def api_key(self) -> str:
        return (self._settings.proxyapi_key or self._settings.proxyapi_api_key).strip()

    @property
    def base_url(self) -> str:
        return self._settings.proxyapi_base_url.rstrip("/")

    async def generate(
        self,
        task: str,
        system_prompt: str,
        user_prompt: str,
        **kwargs: object,
    ) -> str:
        model = MODEL_FOR_TASK.get(task, DEFAULT_MODEL)
        timeout = _timeout(kwargs.pop("timeout", None))
        extra = _request_fields(kwargs)
        started = time.perf_counter()

        if not self.api_key:
            self._record(
                task=task,
                model=model,
                started=started,
                attempts=0,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_text="",
                tokens_in=None,
                tokens_out=None,
                success=False,
                error="Не задан PROXYAPI_KEY",
            )
            raise LLMClientError("Не задан PROXYAPI_KEY. Укажите его в backend/.env")

        last_error = "ProxyAPI не ответил"
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = await self._post(model, system_prompt, user_prompt, extra, timeout)
            except httpx.TimeoutException:
                last_error = "ProxyAPI не ответил вовремя"
            except httpx.TransportError:
                last_error = "Нет соединения с ProxyAPI"
            else:
                if response.status_code in (401, 403):
                    message = self._redact(_auth_error())
                    self._record(
                        task=task,
                        model=model,
                        started=started,
                        attempts=attempt,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        response_text="",
                        tokens_in=None,
                        tokens_out=None,
                        success=False,
                        error=message,
                    )
                    raise LLMClientError(message)
                if response.status_code in _RETRYABLE_STATUS or response.status_code >= 500:
                    last_error = self._redact(_api_error(response))
                elif response.status_code >= 400:
                    message = self._redact(_api_error(response))
                    self._record(
                        task=task,
                        model=model,
                        started=started,
                        attempts=attempt,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        response_text="",
                        tokens_in=None,
                        tokens_out=None,
                        success=False,
                        error=message,
                    )
                    raise LLMClientError(message)
                else:
                    try:
                        text, tokens_in, tokens_out = _parse_completion(response)
                    except LLMClientError as exc:
                        last_error = self._redact(str(exc))
                    else:
                        self._record(
                            task=task,
                            model=model,
                            started=started,
                            attempts=attempt,
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            response_text=text,
                            tokens_in=tokens_in,
                            tokens_out=tokens_out,
                            success=True,
                            error=None,
                        )
                        return text

            if attempt < self._max_attempts:
                await asyncio.sleep(0.5 * (2 ** (attempt - 1)))

        self._record(
            task=task,
            model=model,
            started=started,
            attempts=self._max_attempts,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_text="",
            tokens_in=None,
            tokens_out=None,
            success=False,
            error=last_error,
        )
        raise LLMClientError(last_error) from None

    async def _post(
        self,
        model: str,
        system_prompt: str,
        user_prompt: str,
        extra: dict[str, object],
        timeout: httpx.Timeout,
    ) -> httpx.Response:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        payload: dict[str, object] = {"model": model, "messages": messages, **extra}
        client = self._http()
        return await client.post("/chat/completions", json=payload, timeout=timeout)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(60.0, connect=10.0),
                transport=self._transport,
            )
        return self._client

    def _redact(self, text: str) -> str:
        key = self.api_key
        if key and key in text:
            return text.replace(key, "***")
        return text

    def _record(
        self,
        *,
        task: str,
        model: str,
        started: float,
        attempts: int,
        system_prompt: str,
        user_prompt: str,
        response_text: str,
        tokens_in: int | None,
        tokens_out: int | None,
        success: bool,
        error: str | None,
    ) -> None:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        payload: dict[str, object] = {
            "task": task,
            "model": model,
            "latency_ms": latency_ms,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "success": success,
            "system_chars": len(system_prompt),
            "user_chars": len(user_prompt),
            "response_chars": len(response_text),
            "attempts": attempts,
        }
        if error:
            payload["error"] = error
        log_event(
            logger,
            logging.INFO if success else logging.ERROR,
            "llm_call",
            "Вызов LLM выполнен" if success else "Вызов LLM не выполнен",
            **payload,
        )
        self.last_call = LLMCallStats(
            task=task,
            model=model,
            latency_ms=latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            success=success,
        )


def _timeout(value: object) -> httpx.Timeout:
    if value is None:
        return httpx.Timeout(60.0, connect=10.0)
    if isinstance(value, (int, float)) and value > 0:
        return httpx.Timeout(float(value), connect=min(10.0, float(value)))
    raise LLMClientError("timeout должен быть положительным числом секунд")


def _request_fields(kwargs: dict[str, object]) -> dict[str, object]:
    unknown = sorted(set(kwargs) - _REQUEST_FIELDS)
    if unknown:
        names = ", ".join(unknown)
        raise LLMClientError(f"Неизвестные параметры generate: {names}")
    return dict(kwargs)


def _auth_error() -> str:
    return "ProxyAPI не принял ключ. Проверьте PROXYAPI_KEY"


def _api_error(response: httpx.Response) -> str:
    message = ""
    try:
        body = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            raw = err.get("message") or err.get("code") or ""
            message = " ".join(str(raw).split())
        elif isinstance(err, str):
            message = " ".join(err.split())
    message = message[:180]
    if message:
        return f"ProxyAPI HTTP {response.status_code}: {message}"
    return f"ProxyAPI HTTP {response.status_code}"


def _parse_completion(response: httpx.Response) -> tuple[str, int | None, int | None]:
    try:
        body = response.json()
    except ValueError as exc:
        raise LLMClientError("ProxyAPI вернул ответ не в JSON") from exc
    if not isinstance(body, dict):
        raise LLMClientError("ProxyAPI вернул ответ не в JSON")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMClientError("ProxyAPI вернул пустой список вариантов")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    text = _content_text(content).strip()
    if not text:
        raise LLMClientError("ProxyAPI вернул пустой текст")
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    return text, _as_int(usage.get("prompt_tokens")), _as_int(usage.get("completion_tokens"))


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None
