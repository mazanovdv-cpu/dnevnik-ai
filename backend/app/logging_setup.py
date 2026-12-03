"""Структурированные логи: JSON Lines в файл и тот же поток в stdout (docker logs)."""

import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# Токен бота сидит в URL вида /bot<id>:<secret>/. В журнал попадает только маска.
_BOT_TOKEN = re.compile(r"(?<![A-Za-z0-9_])\d{6,}:[A-Za-z0-9_-]{20,}")
_VK_TOKEN = re.compile(r"vk1\.[A-Za-z0-9._-]{10,}|access_token=[^&\s\"]+")


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"message": _redact(record.getMessage())}
        if record.exc_info and record.exc_info[1] is not None:
            error = record.exc_info[1]
            payload["error"] = _redact(f"{type(error).__name__}: {error}")[:300]
        extra_payload = getattr(record, "payload", None)
        if isinstance(extra_payload, dict):
            payload.update(extra_payload)
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "module": record.name,
            "event_type": getattr(record, "event_type", "log"),
            "payload": payload,
        }
        return json.dumps(event, ensure_ascii=False)


def _redact(text: str) -> str:
    return _VK_TOKEN.sub("***", _BOT_TOKEN.sub("***", text))


def configure_logging(level: str, log_path: str) -> None:
    root = logging.getLogger()
    if getattr(root, "_dnevnik_configured", False):
        return

    root.setLevel(level.upper())
    formatter = JsonLineFormatter()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    path = Path(log_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        file_handler = None
    if file_handler is not None:
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    root._dnevnik_configured = True  # type: ignore[attr-defined]


def log_event(
    logger: logging.Logger,
    level: int,
    event_type: str,
    message: str,
    **payload: object,
) -> None:
    logger.log(level, message, extra={"event_type": event_type, "payload": payload})
