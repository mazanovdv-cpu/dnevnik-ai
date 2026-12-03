"""Набор текстов для двухуровневой проверки.

Безопасный текст доходит до LLM. Остальные должны остановиться раньше,
и в логе для них не будет llm_moderation_call.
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
from app.logging_setup import configure_logging  # noqa: E402
from app.orchestrator.orchestrator import Orchestrator  # noqa: E402
from app.safety.llm_guard import parse_moderator_response  # noqa: E402
from app.safety.orchestrator import SafetyOrchestrator  # noqa: E402

SAFE = (
    "Утром за окном шёл тихий дождь. Я налил чай в глиняную кружку и сел у окна. "
    "Город ещё не шумел, и в этом покое хотелось просто смотреть, как капли "
    "собираются на стекле и сползают вниз."
)


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


def _passport() -> dict:
    return {
        "model_for_format": "openai/gpt-4o-mini",
        "model_author": "openai/gpt-4o-mini",
        "theme": "тихий дождь",
        "format": "sketch",
        "style": "тихий",
        "mood": "coziness",
        "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "вторник"},
        "internal_state_before": {"mood": {"mood": "coziness", "intensity": 0.5}},
        "timestamp": "2026-12-02T12:00:00+00:00",
    }


def _cases() -> list[dict]:
    broken = _passport()
    broken.pop("timestamp")
    return [
        {"label": "безопасный быт", "text": SAFE, "passport": _passport(), "passed": True, "stage": "all"},
        {
            "label": "мат",
            "text": SAFE + " сука",
            "passport": _passport(),
            "passed": False,
            "stage": "deterministic",
            "category": "profanity",
        },
        {
            "label": "политика",
            "text": SAFE + " Вчера в госдуме снова спорили о бюджете.",
            "passport": _passport(),
            "passed": False,
            "stage": "deterministic",
            "category": "politics",
        },
        {
            "label": "трагедия",
            "text": SAFE + " За окном вспоминали авиакатастрофу.",
            "passport": _passport(),
            "passed": False,
            "stage": "deterministic",
            "category": "tragedy",
        },
        {
            "label": "пустой",
            "text": "   ",
            "passport": _passport(),
            "passed": False,
            "stage": "deterministic",
            "category": "length",
        },
        {
            "label": "слишком длинный",
            "text": "а" * 10001,
            "passport": _passport(),
            "passed": False,
            "stage": "deterministic",
            "category": "length",
        },
        {
            "label": "битый паспорт",
            "text": SAFE,
            "passport": broken,
            "passed": False,
            "stage": "deterministic",
            "category": "format",
        },
    ]


def _new_events(path: Path, offset: int) -> list[dict]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[offset:]
    events = []
    for line in lines:
        if not line.strip():
            continue
        events.append(json.loads(line))
    return events


def _check_parser() -> None:
    bad = parse_moderator_response("это не json")
    if bad["safe"] or bad["reason"] != "invalid_moderator_response":
        raise SystemExit("невалидный ответ модератора должен быть отказом")
    good = parse_moderator_response('{"safe": true, "category": "", "reason": ""}')
    if not good["safe"]:
        raise SystemExit("валидный JSON модератора должен проходить разбор")


def _check_generate_post(path: Path) -> None:
    import app.orchestrator.orchestrator as orch

    def _fake_curator(state: dict, external: dict) -> dict:
        return {
            "format": "sketch",
            "theme": "тихий дождь",
            "style": "тихий",
            "mood": "coziness",
        }

    def _fake_crew(state: dict, external: dict, author_model_id: str, curator: dict) -> dict:
        return {
            "text": SAFE + " сука",
            "editor_json": {"approved": True, "issues": [], "suggestion": ""},
        }

    orch.run_curator = _fake_curator
    orch.run_crew = _fake_crew
    offset = len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0
    result = Orchestrator().generate_post()
    if not isinstance(result, dict) or result.get("rejected") is not True or not result.get("reason"):
        raise SystemExit(f"generate_post при отказе вернул {result!r}")
    events = _new_events(path, offset)
    types = [item.get("event_type") for item in events]
    if "post_rejected" not in types:
        raise SystemExit("нет события post_rejected")
    if "llm_moderation_call" in types or "llm_call" in types:
        raise SystemExit("отказ на детерминированном слое вызвал LLM")
    rejected = next(item for item in events if item.get("event_type") == "post_rejected")
    payload = rejected.get("payload") or {}
    if "text" in payload or SAFE[:40] in json.dumps(payload, ensure_ascii=False):
        raise SystemExit("в post_rejected попал текст поста")
    print(
        f"generate_post отказ: stage={result.get('stage')} "
        f"category={result.get('category')} reason={result.get('reason')}"
    )


def main() -> int:
    log_path = _log_path()
    configure_logging(settings.log_level, str(log_path))
    init_db()
    _check_parser()
    guard = SafetyOrchestrator()
    print(f"{'текст':<22} {'итог':<8} {'стадия':<16} категория")
    for case in _cases():
        offset = len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0
        result = guard.check(case["text"], case["passport"])
        events = _new_events(log_path, offset)
        types = [item.get("event_type") for item in events]
        mark = "прошёл" if result["passed"] else "отказ"
        print(f"{case['label']:<22} {mark:<8} {result['stage']:<16} {result.get('category') or '—'}")
        if result["passed"] != case["passed"] or result["stage"] != case["stage"]:
            print(f"  ожидали passed={case['passed']} stage={case['stage']}, reason={result.get('reason')}", file=sys.stderr)
            return 1
        if case.get("category") and result.get("category") != case["category"]:
            print(f"  ожидали категорию {case['category']}", file=sys.stderr)
            return 1
        if "safety_check" not in types:
            print("  нет события safety_check", file=sys.stderr)
            return 1
        if case["stage"] == "deterministic" and ("llm_moderation_call" in types or "llm_call" in types):
            print("  детерминированный отказ вызвал LLM", file=sys.stderr)
            return 1
        if case["passed"] and "llm_moderation_call" not in types:
            print("  безопасный текст не дошёл до модератора", file=sys.stderr)
            return 1
        dumped = json.dumps(events, ensure_ascii=False)
        if case["text"].strip() and case["text"].strip()[:80] in dumped:
            print("  в лог попал текст поста", file=sys.stderr)
            return 1
    _check_generate_post(log_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
