"""Пять условных дней внутренней жизни.

Каждый день читает сводку для промпта и обновляет состояние фиктивными
метриками. Повторный init_db не пересоздаёт файл и не падает.
Сид генератора фиксирован, чтобы прогон можно было повторить.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.config import settings  # noqa: E402
from app.db import init_db  # noqa: E402
from app.internal_state import InternalState  # noqa: E402
from app.internal_state.state import metrics_target  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402

DAYS = (
    {"likes": 3, "comments": 1},
    {"likes": 12, "comments": 4},
    {"likes": 1, "comments": 0},
    {"likes": 20, "comments": 6},
    {"likes": 4, "comments": 1},
)


def _log_path() -> Path:
    path = Path(settings.log_jsonl_path)
    if not path.is_absolute():
        path = BACKEND_ROOT / path
    return path


def _fmt_traits(traits: dict[str, float]) -> str:
    return "  ".join(f"{name}={traits[name]:.2f}" for name in ("optimism", "reflectiveness", "irony"))


def main() -> int:
    configure_logging(settings.log_level, str(_log_path()))
    init_db()
    state = InternalState(seed=42)
    print("Старт ", state.get_current_mood()["mood"], f"{state.get_current_mood()['intensity']:.2f}")
    print("Черты ", _fmt_traits(state.get_character_traits()))
    print()

    contradictions = 0
    for index, metrics in enumerate(DAYS, start=1):
        before = state.get_state_for_prompt()
        if not isinstance(before, dict) or "mood" not in before or "traits" not in before:
            print("get_state_for_prompt вернул не сводку", file=sys.stderr)
            return 1
        state.update_after_post(None, metrics)
        after_mood = state.get_current_mood()
        after_traits = state.get_character_traits()
        target = metrics_target(metrics)
        mood_name = after_mood["mood"]
        if target == "joy" and mood_name != "joy":
            contradictions += 1
        print(
            f"День {index}  likes={metrics['likes']} comments={metrics['comments']}  толчок метрик → {target}"
        )
        print(
            f"        {before['mood']['mood']} {before['mood']['intensity']:.2f}"
            f" → {mood_name} {after_mood['intensity']:.2f}"
            f"  источник={after_mood['source']}  ветка={after_mood['context'].get('branch')}"
        )
        print(f"        черты {_fmt_traits(after_traits)}")

    prompt = state.get_state_for_prompt()
    memory_n = len(prompt["recent_memory"])
    timeline_n = len(prompt["mood_last_7_days"])
    print()
    print(f"Сводка для промпта: память {memory_n} из 3, линия настроения {timeline_n} точек")
    print(f"Дней, где аудитории «тепло», а настроение не joy: {contradictions}")
    init_db()
    print("Повторный init_db: ок")
    if memory_n != 3 or timeline_n < 5:
        print("Сводка для промпта не сошлась", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
