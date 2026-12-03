"""Два шага: сначала куратор, затем автор и редактор.

Автор создаётся заново на каждый вызов и получает id, который оркестратор
уже выбрал по model_hint. Куратор и редактор берут поле model из agents.jsonc
или дефолт агента. LLM — объект CrewAI: адрес и ключ те же, что у ProxyAPI.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
from pathlib import Path

import json5

os.environ.setdefault("LITELLM_LOG", "ERROR")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")

from crewai import Agent, Crew, LLM, Process, Task

from app.config import settings
from app.llm_client.models import resolve_model

CONFIG_DIR = Path(__file__).resolve().parent / "config"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_QUIET_LOGGERS = ("crewai", "LiteLLM", "litellm", "httpx", "httpcore", "openai")


def load_jsonc(path: Path) -> dict:
    return json5.loads(path.read_text(encoding="utf-8"))


def run_curator(state: dict, external_context: dict) -> dict | None:
    """Только куратор. Агент создаётся на этот вызов и нигде не хранится."""
    _quiet_loggers()
    agents_spec = load_jsonc(CONFIG_DIR / "agents.jsonc")
    tasks_spec = load_jsonc(CONFIG_DIR / "tasks.jsonc")
    curator = _agent(agents_spec["curator"], _llm_for(_model_for_spec(agents_spec["curator"], "curator")))
    choose = Task(
        description=tasks_spec["choose_post"]["description"],
        expected_output=tasks_spec["choose_post"]["expected_output"],
        agent=curator,
    )
    crew = Crew(
        agents=[curator],
        tasks=[choose],
        process=Process.sequential,
        verbose=False,
        memory=False,
    )
    result = crew.kickoff(
        inputs={
            "state_json": json.dumps(state, ensure_ascii=False),
            "external_context_json": json.dumps(external_context, ensure_ascii=False),
        }
    )
    raw_outputs = _task_outputs(result)
    return parse_json_object(raw_outputs[0] if raw_outputs else "")


def configured_model(agent: str) -> str:
    """Ключ или id из agents.jsonc. Пустая строка — поля model нет."""
    spec = load_jsonc(CONFIG_DIR / "agents.jsonc").get(agent) or {}
    if not isinstance(spec, dict):
        return ""
    return str(spec.get("model") or "").strip()


def run_crew(state: dict, external_context: dict, author_model_id: str, curator: dict) -> dict:
    """Автор и редактор. Автор каждый раз новый, с уже выбранной моделью.

    state и external_context остаются в подписи: их уже использовал куратор.
    """
    _quiet_loggers()
    agents_spec = load_jsonc(CONFIG_DIR / "agents.jsonc")
    tasks_spec = load_jsonc(CONFIG_DIR / "tasks.jsonc")
    author = _agent(agents_spec["author"], _llm_for(author_model_id))
    editor = _agent(agents_spec["editor"], _llm_for(_model_for_spec(agents_spec["editor"], "editor")))
    write = Task(
        description=tasks_spec["write_post"]["description"],
        expected_output=tasks_spec["write_post"]["expected_output"],
        agent=author,
    )
    review = Task(
        description=tasks_spec["review_post"]["description"],
        expected_output=tasks_spec["review_post"]["expected_output"],
        agent=editor,
        context=[write],
    )
    crew = Crew(
        agents=[author, editor],
        tasks=[write, review],
        process=Process.sequential,
        verbose=False,
        memory=False,
    )
    result = crew.kickoff(
        inputs={"curator_json": json.dumps(curator, ensure_ascii=False)}
    )
    raw_outputs = _task_outputs(result)
    text = (raw_outputs[0] if raw_outputs else "").strip()
    editor_raw = raw_outputs[1] if len(raw_outputs) > 1 else ""
    return {"text": text, "editor_json": parse_editor(editor_raw)}


def parse_json_object(raw: str) -> dict | None:
    text = _FENCE.sub("", (raw or "").strip()).strip()
    value = _loads_object(text)
    if value is not None:
        return value
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    return _loads_object(text[start : end + 1])


def parse_editor(raw: str) -> dict:
    data = parse_json_object(raw)
    if not isinstance(data, dict) or "approved" not in data:
        return {
            "approved": False,
            "issues": ["редактор вернул не JSON"],
            "suggestion": "",
        }
    issues = data.get("issues")
    if not isinstance(issues, list):
        issues = []
    suggestion = data.get("suggestion")
    return {
        "approved": _as_bool(data.get("approved")),
        "issues": [str(item) for item in issues][:20],
        "suggestion": suggestion if isinstance(suggestion, str) else "",
    }


def _model_for_spec(spec: dict, agent: str) -> str:
    return resolve_model(None, agent, str(spec.get("model") or ""))


def _llm_for(model_id: str) -> LLM:
    return LLM(
        model=model_id,
        base_url=settings.proxyapi_base_url,
        api_key=settings.proxyapi_key or settings.proxyapi_api_key,
        temperature=0.8,
        timeout=90,
    )


def _agent(spec: dict, llm: LLM) -> Agent:
    kwargs: dict = {
        "role": spec["role"],
        "goal": spec["goal"],
        "backstory": spec["backstory"],
        "verbose": bool(spec.get("verbose", False)),
        "llm": llm,
    }
    if "allow_delegation" in inspect.signature(Agent.__init__).parameters:
        kwargs["allow_delegation"] = bool(spec.get("allow_delegation", False))
    return Agent(**kwargs)


def _task_outputs(result: object) -> list[str]:
    outputs = getattr(result, "tasks_output", None)
    if isinstance(outputs, list) and outputs:
        return [_output_text(item) for item in outputs]
    raw = getattr(result, "raw", None)
    if isinstance(raw, str):
        return [raw]
    return [str(result)]


def _output_text(item: object) -> str:
    for attr in ("raw", "output"):
        value = getattr(item, attr, None)
        if isinstance(value, str):
            return value
    return str(item)


def _loads_object(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "1", "да"}
    return False


class _DropVendorNoise(logging.Filter):
    """LiteLLM пишет расход токенов в корневой логгер. В наш журнал это не нужно."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "root":
            return True
        message = record.getMessage()
        return not message.startswith(("OpenAI API", "Failed to connect to OpenAI"))


def _quiet_loggers() -> None:
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.ERROR)
    noise = _DropVendorNoise()
    for handler in logging.getLogger().handlers:
        if not any(isinstance(item, _DropVendorNoise) for item in handler.filters):
            handler.addFilter(noise)
