"""Два коротких вызова ProxyAPI: creative и routine.

Загружает backend/.env через Settings. Печатает текст, модель, задержку и токены.
Полные промпты и ответы в лог не пишет — это делает LLMClient.
При ошибке ключа или сети печатает одну строку и выходит с кодом 1, без трейсбека.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.llm_client import LLMClient, LLMClientError  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402

SYSTEM_PROMPT = "Ты пишешь по-русски, без предисловий."
USER_PROMPT = "Напиши 2 строки о дожде"


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


async def _run() -> int:
    configure_logging(settings.log_level, str(_log_path()))
    async with LLMClient() as client:
        for task in ("creative", "routine"):
            try:
                text = await client.generate(
                    task,
                    SYSTEM_PROMPT,
                    USER_PROMPT,
                    max_tokens=80,
                )
            except LLMClientError as exc:
                print(exc, file=sys.stderr)
                return 1
            stats = client.last_call
            tokens_in = "—" if stats is None or stats.tokens_in is None else stats.tokens_in
            tokens_out = "—" if stats is None or stats.tokens_out is None else stats.tokens_out
            model = stats.model if stats is not None else "?"
            latency = stats.latency_ms if stats is not None else "—"
            print(
                f"task={task} model={model} latency_ms={latency} "
                f"tokens_in={tokens_in} tokens_out={tokens_out}"
            )
            print(text)
            print()
    return 0


def main() -> int:
    try:
        return asyncio.run(_run())
    except LLMClientError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
