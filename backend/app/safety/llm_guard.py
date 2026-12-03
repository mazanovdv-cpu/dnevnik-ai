"""LLM-модератор. Один вызов llm_client, без CrewAI.

Промпт читается из config.jsonc при каждом вызове.
Текст поста в лог не пишется: только safe, category и latency.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from pathlib import Path

import json5

from app.llm_client import LLMClient, LLMClientError
from app.logging_setup import log_event

logger = logging.getLogger(__name__)

_CONFIG_PATH = Path(__file__).with_name("config.jsonc")


def run_llm_guard(text: str, passport: dict) -> dict:
    """Модерация. Невалидный ответ модели считается отказом."""
    user_prompt = _user_prompt(text, passport)
    started = time.perf_counter()
    try:
        raw = _run(_generate(user_prompt))
    except Exception as exc:
        latency = int((time.perf_counter() - started) * 1000)
        verdict = {
            "safe": False,
            "category": "error",
            "reason": "invalid_moderator_response" if not isinstance(exc, LLMClientError) else "moderator_unavailable",
        }
        _log(verdict, latency)
        return verdict
    latency = int((time.perf_counter() - started) * 1000)
    verdict = parse_moderator_response(raw)
    _log(verdict, latency)
    return verdict


def parse_moderator_response(raw: str) -> dict:
    """Строгий JSON модератора. Всё остальное — отказ."""
    data = _extract_object(raw)
    if not isinstance(data, dict) or not isinstance(data.get("safe"), bool):
        return {"safe": False, "category": "invalid", "reason": "invalid_moderator_response"}
    category = data.get("category", "")
    reason = data.get("reason", "")
    if not isinstance(category, str) or not isinstance(reason, str):
        return {"safe": False, "category": "invalid", "reason": "invalid_moderator_response"}
    return {"safe": data["safe"], "category": category.strip(), "reason": reason.strip()[:300]}


async def _generate(user_prompt: str) -> str:
    async with LLMClient() as client:
        return await client.generate(
            "moderation",
            _system_prompt(),
            user_prompt,
            temperature=0,
            max_tokens=200,
        )


def _system_prompt() -> str:
    data = json5.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    prompt = data.get("system_prompt") if isinstance(data, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        raise LLMClientError("в safety/config.jsonc нет system_prompt")
    return prompt.strip()


def _user_prompt(text: str, passport: dict) -> str:
    meta = passport if isinstance(passport, dict) else {}
    return (
        f"Формат: {meta.get('format', '')}. "
        f"Тема: {meta.get('theme', '')}. "
        f"Настроение: {meta.get('mood', '')}.\n\n"
        f"Текст:\n{text}"
    )


def _extract_object(raw: str) -> dict | None:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


def _log(verdict: dict, latency: int) -> None:
    log_event(
        logger,
        logging.INFO,
        "llm_moderation_call",
        "Модератор ответил",
        safe=bool(verdict["safe"]),
        category=verdict.get("category") or "",
        latency=latency,
    )


def _run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict = {}

    def _thread() -> None:
        box["value"] = asyncio.run(coro)

    worker = threading.Thread(target=_thread)
    worker.start()
    worker.join()
    if "value" not in box:
        raise RuntimeError("модератор не вернул ответ")
    return box["value"]
