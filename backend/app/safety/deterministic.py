"""Быстрая проверка без LLM: стоп-слова, длина и поля паспорта.

Список слов читается из stopwords.json при каждом вызове, поэтому правка
файла действует сразу. Пустой список у категории выключает её.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

_STOPWORDS_PATH = Path(__file__).with_name("stopwords.json")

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

# Короткий корень берёт мало букв окончания, чтобы «лох» не цеплял «лохматый».
_TOKEN = re.compile(r"[a-zа-я0-9]+", re.IGNORECASE)


def check_stopwords(text: str) -> dict:
    """Все включённые категории. Совпадение по корню, без учёта регистра."""
    normalized = _normalize(text)
    tokens = _TOKEN.findall(normalized)
    lists = _load_stopwords()
    for category, entries in lists.items():
        matched = [entry for entry in entries if _entry_hits(entry, normalized, tokens)]
        if matched:
            return {"passed": False, "category": category, "matched": matched}
    return {"passed": True, "category": "", "matched": []}


def check_format(passport: dict) -> dict:
    """Обязательные поля паспорта. Пустая строка считается отсутствием поля."""
    if not isinstance(passport, dict):
        return {"passed": False, "missing": list(PASSPORT_FIELDS)}
    missing = []
    for name in PASSPORT_FIELDS:
        if name not in passport or passport[name] is None:
            missing.append(name)
            continue
        if isinstance(passport[name], str) and not passport[name].strip():
            missing.append(name)
    return {"passed": not missing, "missing": missing}


def check_length(text: str, min_len: int = 50, max_len: int = 10000) -> dict:
    """Длина текста без краевых пробелов."""
    length = len((text or "").strip())
    passed = min_len <= length <= max_len
    return {"passed": passed, "length": length, "min_len": min_len, "max_len": max_len}


def run_deterministic(text: str, passport: dict) -> dict:
    """Все три проверки. Причина — первая неудача: паспорт, затем длина, затем слова."""
    form = check_format(passport)
    length = check_length(text)
    words = check_stopwords(text)
    details = {"format": form, "length": length, "stopwords": words, "category": ""}
    if not form["passed"]:
        details["category"] = "format"
        return {
            "passed": False,
            "reason": "нет полей паспорта: " + ", ".join(form["missing"]),
            "category": "format",
            "details": details,
        }
    if not length["passed"]:
        details["category"] = "length"
        return {
            "passed": False,
            "reason": (
                f"длина текста {length['length']} вне диапазона "
                f"{length['min_len']}–{length['max_len']}"
            ),
            "category": "length",
            "details": details,
        }
    if not words["passed"]:
        details["category"] = words["category"]
        return {
            "passed": False,
            "reason": f"стоп-слова: {words['category']}",
            "category": words["category"],
            "details": details,
        }
    return {"passed": True, "reason": "", "category": "", "details": details}


def _load_stopwords() -> dict[str, list[str]]:
    raw = json.loads(_STOPWORDS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    loaded: dict[str, list[str]] = {}
    for category, entries in raw.items():
        if not isinstance(entries, list):
            continue
        words = [str(item).strip() for item in entries if str(item).strip()]
        if words:
            loaded[str(category)] = words
    return loaded


def _normalize(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def _entry_hits(entry: str, normalized: str, tokens: list[str]) -> bool:
    stem = _normalize(entry)
    if stem.startswith("re:"):
        try:
            return re.search(stem[3:], normalized) is not None
        except re.error:
            return False
    if " " in stem:
        pattern = r"(?<![a-zа-я0-9])" + re.escape(stem) + r"(?![a-zа-я0-9])"
        return re.search(pattern, normalized) is not None
    for token in tokens:
        if token == stem:
            return True
        if token.startswith(stem) and len(token) - len(stem) <= _ending_limit(stem):
            return True
    return False


def _ending_limit(stem: str) -> int:
    """До 3 букв у короткого корня и до 8 у длинного: «смерт» → «смертность»."""
    return 3 if len(stem) <= 4 else 8
