"""Три тестовых поста: формат и обе модели паспорта должны совпасть.

Повторный запуск не закреплён зерном случайности: формат может меняться.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.agents.crew import configured_model  # noqa: E402
from app.llm_client.models import resolve_model  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402
from app.orchestrator import Orchestrator  # noqa: E402

RUNS = 3

PASSPORT_FIELDS = (
    "model_for_format",
    "model_author",
    "theme",
    "format",
    "style",
    "mood",
    "external_context",
    "internal_state_before",
    "timestamp",
)


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


def _latest_post_generated(path: Path, offset: int) -> dict | None:
    if not path.exists():
        return None
    for line in reversed(path.read_text(encoding="utf-8").splitlines()[offset:]):
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("event_type") == "post_generated":
            return event.get("payload") or {}
    return None


def _check_resolver() -> None:
    if resolve_model("creative_strong", "author") != "deepseek/deepseek-chat":
        raise SystemExit("creative_strong не смотрит на deepseek-chat")
    if resolve_model("poetic", "author") != "openai/gpt-4o-mini":
        raise SystemExit("poetic не смотрит на gpt-4o-mini")
    if resolve_model("creative_fast", "author") != "openai/gpt-4o-mini":
        raise SystemExit("creative_fast не смотрит на gpt-4o-mini")
    empty = resolve_model(None, "author", configured_model("author"))
    if resolve_model("", "author") != "openai/gpt-4o-mini" or empty != "openai/gpt-4o-mini":
        raise SystemExit(f"пустой model_hint не взял дефолт автора: {empty}")
    if resolve_model("нет_такой", "author") != resolve_model(None, "author"):
        raise SystemExit("неизвестная подсказка должна падать в дефолт")
    if resolve_model(None, "moderator") != "deepseek/deepseek-chat":
        raise SystemExit("модератор ушёл с deepseek-chat")
    print("resolve_model: creative_strong -> deepseek/deepseek-chat, пустой hint -> дефолт агента")


def main() -> int:
    _check_resolver()
    log_path = _log_path()
    configure_logging(settings.log_level, str(log_path))
    init_db()
    formats: list[str] = []
    for number in range(1, RUNS + 1):
        offset = len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0
        try:
            result = Orchestrator().generate_post()
        except Exception as exc:
            print(f"Прогон {number}: пост не собран: {exc}", file=sys.stderr)
            return 1
        if result is None:
            print(f"Прогон {number}: пост не собран. Событие orchestrator_error.", file=sys.stderr)
            return 1
        if result.get("rejected"):
            print(
                f"Прогон {number}: отклонён проверкой безопасности: "
                f"{result.get('stage')} / {result.get('category')} / {result.get('reason')}",
                file=sys.stderr,
            )
            return 1

        passport = result["passport"]
        missing = [name for name in PASSPORT_FIELDS if name not in passport]
        if missing:
            print(f"Прогон {number}: в паспорте нет полей: " + ", ".join(missing), file=sys.stderr)
            return 1
        hint = str(passport.get("model_hint") or "")
        expected = resolve_model(hint or None, "author", configured_model("author"))
        curator_expected = resolve_model(None, "curator", configured_model("curator"))
        if result.get("status") != "pending" or not result.get("post_id"):
            print(f"Прогон {number}: пост не встал в очередь аудита: {result.get('status')}", file=sys.stderr)
            return 1
        if passport["model_author"] != expected or passport["model_author"] != passport["model_for_format"]:
            print(
                f"Прогон {number}: автор не совпал с model_hint: "
                f"hint={hint or 'empty'} "
                f"model_author={passport['model_author']} expected={expected}",
                file=sys.stderr,
            )
            return 1
        if passport.get("model_curator") != curator_expected:
            print(
                f"Прогон {number}: куратор не совпал с дефолтом: "
                f"{passport.get('model_curator')} != {curator_expected}",
                file=sys.stderr,
            )
            return 1
        payload = _latest_post_generated(log_path, offset)
        if not payload or payload.get("model_author") != payload.get("model_for_format"):
            print(f"Прогон {number}: в post_generated модели не совпали: {payload}", file=sys.stderr)
            return 1

        formats.append(passport["format"])
        print(
            f"прогон {number}: format={passport['format']} "
            f"model_hint={hint or 'empty'} "
            f"model_author={passport['model_author']} "
            f"model_curator={passport['model_curator']} "
            f"text_length={len(result['text'])} "
            f"post_id={result['post_id']} status={result['status']}"
        )
        print(result["text"])
        print()

    if len(set(formats)) < 2:
        print(
            "Куратор три раза выбрал один формат (" + ", ".join(formats) + "). "
            "Совпадение моделей проверено, разнообразия форматов в этой серии нет.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
