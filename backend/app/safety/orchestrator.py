"""Сначала детерминированный слой. LLM вызывается только если он пропустил текст."""

from __future__ import annotations

import logging

from app.logging_setup import log_event
from app.safety.deterministic import run_deterministic
from app.safety.llm_guard import run_llm_guard

logger = logging.getLogger(__name__)


class SafetyOrchestrator:
    def check(self, text: str, passport: dict) -> dict:
        det_result = run_deterministic(text, passport)
        if not det_result["passed"]:
            result = {
                "passed": False,
                "stage": "deterministic",
                "reason": det_result["reason"],
                "category": det_result.get("category") or "",
            }
            _log(result)
            return result

        llm_result = run_llm_guard(text, passport)
        if not llm_result["safe"]:
            result = {
                "passed": False,
                "stage": "llm",
                "reason": llm_result["reason"],
                "category": llm_result.get("category") or "",
            }
            _log(result)
            return result

        result = {"passed": True, "stage": "all", "reason": "", "category": ""}
        _log(result)
        return result


def _log(result: dict) -> None:
    payload = {
        "passed": result["passed"],
        "stage": result["stage"],
        "reason": result["reason"],
    }
    if result.get("category"):
        payload["category"] = result["category"]
    log_event(logger, logging.INFO, "safety_check", "Проверка безопасности", **payload)
