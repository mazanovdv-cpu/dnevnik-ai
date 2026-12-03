"""Клиент ProxyAPI и выбор модели по задаче."""

from app.llm_client.client import LLMCallStats, LLMClient, LLMClientError
from app.llm_client.models import DEFAULT_MODEL, MODEL_FOR_TASK

__all__ = [
    "DEFAULT_MODEL",
    "LLMCallStats",
    "LLMClient",
    "LLMClientError",
    "MODEL_FOR_TASK",
]
