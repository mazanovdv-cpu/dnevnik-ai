"""Реестр моделей. Куратор выбирает подсказку, код достаёт id.

Принцип: сначала пригодность к задаче, затем цена. Бюджетный выбор здесь не считается.
Идентификатор ProxyAPI — «вендор/имя». Короткое имя без вендора шлюз может подменить.

Художник сюда не входит: его модель в backend/app/visual/config.jsonc.
"""

from __future__ import annotations

MODEL_REGISTRY = {
    "gpt-4o-mini": {
        "id": "openai/gpt-4o-mini",
        "strength": "fast",
        "cost": "low",
        "best_for": ["routine", "sketch", "poem"],
    },
    "deepseek-chat": {
        "id": "deepseek/deepseek-chat",
        "strength": "balanced",
        "cost": "medium",
        "best_for": ["prose", "moderation", "creative"],
    },
}

MODEL_HINT_TO_ID = {
    "creative_fast": "gpt-4o-mini",
    "creative_strong": "deepseek-chat",
    "poetic": "gpt-4o-mini",
    "routine": "gpt-4o-mini",
    "moderation": "deepseek-chat",
}

DEFAULT_MODEL_FOR_AGENT = {
    "curator": "gpt-4o-mini",
    "author": "gpt-4o-mini",
    "editor": "gpt-4o-mini",
    "moderator": "deepseek-chat",
}

DEFAULT_MODEL = "openai/gpt-4o-mini"

# Safety и llm_client.generate читают этот словарь. Значения берутся из реестра.
MODEL_FOR_TASK = {
    "creative": MODEL_REGISTRY["gpt-4o-mini"]["id"],
    "moderation": MODEL_REGISTRY[DEFAULT_MODEL_FOR_AGENT["moderator"]]["id"],
    "routine": MODEL_REGISTRY[DEFAULT_MODEL_FOR_AGENT["curator"]]["id"],
}

# Прежний маппинг формата. Автор больше не берёт модель отсюда: её даёт model_hint.
MODEL_FOR_FORMAT = {
    "poem": MODEL_REGISTRY["gpt-4o-mini"]["id"],
    "prose": MODEL_REGISTRY["deepseek-chat"]["id"],
    "sketch": MODEL_REGISTRY["gpt-4o-mini"]["id"],
}


def resolve_model(model_hint: str | None, agent: str, spec_model: str | None = None) -> str:
    """Id модели по подсказке куратора, иначе по полю model агента, иначе по дефолту."""
    hint = (model_hint or "").strip()
    if hint and hint in MODEL_HINT_TO_ID:
        entry = MODEL_REGISTRY.get(MODEL_HINT_TO_ID[hint])
        if entry:
            return str(entry["id"])
    raw = (spec_model or "").strip()
    if raw:
        if raw in MODEL_REGISTRY:
            return str(MODEL_REGISTRY[raw]["id"])
        return raw
    key = DEFAULT_MODEL_FOR_AGENT.get(agent, "gpt-4o-mini")
    return str(MODEL_REGISTRY.get(key, {"id": DEFAULT_MODEL})["id"])
