# Выбор модели

Куратор решает, кто пишет текст. Реестр только переводит его подсказку в id модели ProxyAPI.

```
куратор → model_hint → resolve_model() → id модели → автор
```

`backend/app/llm_client/models.py` хранит три вещи:

- `MODEL_REGISTRY` — какие модели доступны, их id, сила, цена и для чего они удобны.
- `MODEL_HINT_TO_ID` — подсказка куратора (`creative_fast`, `creative_strong`, `poetic`) на ключ реестра.
- `DEFAULT_MODEL_FOR_AGENT` — модель роли, если подсказки нет.

`resolve_model(model_hint, agent, spec_model)` идёт по порядку: известная подсказка, затем поле `model` из `agents.jsonc`, затем дефолт роли. Неизвестная подсказка считается пустой. Бюджет здесь не считается.

Куратор и редактор подсказку не получают. Им хватает поля `model` в `agents.jsonc`. Автор создаётся заново на каждый пост с id, который уже посчитал оркестратор. В паспорте `model_author` — этот id, `model_curator` — модель, на которой шёл куратор, `model_hint` — сама подсказка. `model_for_format` дублирует `model_author`, чтобы старые читатели паспорта не потеряли поле.

Художник отдельно: `backend/app/visual/config.jsonc`. Модерация safety читает `MODEL_FOR_TASK["moderation"]`; значение собрано из того же реестра.

Остальной контур — в `README.md`, промпты — в `docs/promts-agents.md`.
