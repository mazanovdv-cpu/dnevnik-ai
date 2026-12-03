"""Русские подписи паспорта. Неизвестный ключ возвращается как есть.

Название модели не переводится: читатель видит model_id.
"""

from __future__ import annotations

FORMAT_LABELS = {
    "poem": "Стихотворение",
    "prose": "Проза",
    "sketch": "Текстовая зарисовка",
}

MOOD_LABELS = {
    "joy": "радость",
    "sadness": "грусть",
    "anxiety": "тревога",
    "coziness": "уют",
    "anger": "злость",
    "inspiration": "вдохновение",
    "apathy": "апатия",
    "nostalgia": "ностальгия",
}

WEEKDAY_LABELS = {
    "monday": "понедельник",
    "tuesday": "вторник",
    "wednesday": "среда",
    "thursday": "четверг",
    "friday": "пятница",
    "saturday": "суббота",
    "sunday": "воскресенье",
}

_CONTEXT_LABELS = {
    "weather": "погода",
    "news": "новости",
    "weekday": "день недели",
}


def translate_model(value: object) -> str:
    return _text(value)


def translate_format(value: object) -> str:
    return _lookup(FORMAT_LABELS, value)


def translate_mood(value: object) -> str:
    return _lookup(MOOD_LABELS, value)


def passport_model_lines(passport: object) -> list[tuple[str, str]]:
    """Подписи моделей. Старый паспорт без куратора остаётся строкой «Модель ИИ»."""
    meta = passport if isinstance(passport, dict) else {}
    curator = _text(meta.get("model_curator")).strip()
    author = _text(meta.get("model_author") or meta.get("model_for_format")).strip()
    illustrator = _text(meta.get("model_illustrator") or meta.get("illustration_model")).strip()
    if curator:
        lines = [
            ("Модель ИИ (Куратор)", translate_model(curator)),
            ("Текст писал (Автор)", translate_model(author)),
        ]
    else:
        legacy = _text(meta.get("model_for_format") or meta.get("model_author")).strip()
        lines = [("Модель ИИ", translate_model(legacy))]
    if illustrator:
        lines.append(("Иллюстрация", translate_model(illustrator)))
    return lines


def translate_context(value: object) -> str:
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            label = _CONTEXT_LABELS.get(str(key), str(key))
            shown = _lookup(WEEKDAY_LABELS, item) if str(key) == "weekday" else _text(item)
            parts.append(f"{label}: {shown}")
        return ", ".join(parts)
    return _text(value)


def _lookup(table: dict[str, str], value: object) -> str:
    text = _text(value)
    return table.get(text.casefold(), text)


def _text(value: object) -> str:
    if value is None:
        return ""
    return str(value)
