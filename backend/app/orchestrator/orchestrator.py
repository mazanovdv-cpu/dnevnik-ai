"""Оркестратор — обычный класс, не агент. Он не пишет текст, а ведёт шаги."""

from __future__ import annotations

import logging
import random

from app.agents.crew import configured_model, run_crew, run_curator
from app.internal_state import InternalState
from app.llm_client.models import resolve_model
from app.db import get_db
from app.logging_setup import log_event
from app.models.constants import MOODS, POST_FORMATS, utcnow
from app.models.post import Post
from app.safety import SafetyOrchestrator
from app.verification.telegram_bot import send_for_verification, telegram_configured
from app.visual.generator import ImageGenerationError, ImageGenerator

logger = logging.getLogger(__name__)
# Куратор просит набросок чаще, чем дневник. Генерация остаётся примерно у трети таких просьб.
_ILLUSTRATION_RATE = 0.3


def get_stub_context() -> dict[str, str]:
    """Внешний фон до подключения погоды и новостей. Значения нарочно фиксированные."""
    return {"weather": "облачно, +5", "news": "—", "weekday": "вторник"}


class Orchestrator:
    def generate_post(self) -> dict | None:
        state = InternalState().get_state_for_prompt()
        external_context = get_stub_context()
        try:
            curator = run_curator(state, external_context)
        except Exception as exc:
            _fail(_short_error(exc))
            return None

        problem = _curator_problem(curator)
        if problem:
            _fail(problem)
            return None
        assert isinstance(curator, dict)

        hint = str(curator.get("model_hint") or "").strip()
        author_model_id = resolve_model(hint or None, "author", configured_model("author"))
        curator_model_id = resolve_model(None, "curator", configured_model("curator"))
        try:
            result = run_crew(state, external_context, author_model_id, curator)
        except Exception as exc:
            _fail(_short_error(exc))
            return None

        text = str(result.get("text") or "").strip()
        if not text:
            _fail("автор вернул пустой текст")
            return None

        editor = result.get("editor_json")
        if not isinstance(editor, dict):
            editor = {"approved": False, "issues": ["нет вердикта редактора"], "suggestion": ""}

        passport = {
            "model_curator": curator_model_id,
            "model_hint": hint,
            "model_for_format": author_model_id,
            "model_author": author_model_id,
            "theme": str(curator["theme"]).strip(),
            "format": curator["format"],
            "style": str(curator["style"]).strip(),
            "mood": curator["mood"],
            "external_context": external_context,
            "internal_state_before": state,
            "timestamp": utcnow().isoformat(),
        }
        safety = SafetyOrchestrator().check(text, passport)
        if not safety["passed"]:
            log_event(
                logger,
                logging.INFO,
                "post_rejected",
                "Пост не прошёл проверку, день пропущен",
                stage=safety["stage"],
                reason=safety["reason"],
                category=safety.get("category") or "",
                passport_meta=_passport_meta(passport, text),
            )
            return {
                "rejected": True,
                "reason": safety["reason"],
                "stage": safety["stage"],
                "category": safety.get("category") or "",
            }
        _attach_illustration(passport, curator)
        log_event(
            logger,
            logging.INFO,
            "post_generated",
            "Тестовый пост собран",
            text_length=len(text),
            format=passport["format"],
            mood=passport["mood"],
            model_curator=passport["model_curator"],
            model_hint=passport.get("model_hint") or "",
            model_for_format=passport["model_for_format"],
            model_author=passport["model_author"],
            model_illustrator=passport.get("model_illustrator") or "",
            approved=bool(editor.get("approved")),
        )
        post_id = _save_pending(text, passport, editor, safety)
        _send_to_auditor(post_id, text, passport, editor, safety)
        return {
            "post_id": post_id,
            "status": "pending",
            "passport": passport,
            "text": text,
            "editor_verdict": editor,
            "safety_result": safety,
            "image_path": passport.get("image_path") or "",
        }


def _attach_illustration(passport: dict, curator: dict) -> None:
    """Картинка только у прошедшего safety текстового поста. Сбой генерации пост не отменяет."""
    scene = str(curator.get("illustration_prompt") or "").strip()
    if not scene:
        return
    if random.random() >= _ILLUSTRATION_RATE:
        log_event(
            logger,
            logging.INFO,
            "illustration_skipped",
            "Сцена есть, иллюстрация в этот раз не нужна",
            prompt_length=len(scene),
        )
        return
    passport["illustration_prompt"] = scene
    generator = ImageGenerator()
    try:
        passport["image_path"] = generator.generate(scene)
        passport["model_illustrator"] = generator.last_model or str(generator.config.get("model") or "")
    except (ImageGenerationError, OSError) as exc:
        log_event(
            logger,
            logging.ERROR,
            "image_generation_failed",
            "Пост останется без иллюстрации",
            prompt_length=len(scene),
            error=_short_error(exc),
        )


def _save_pending(text: str, passport: dict, editor: dict, safety: dict) -> int:
    """Строка поста до решения аудитора. В паспортной копии лежат вердикт и safety."""
    stored = dict(passport)
    issues = editor.get("issues")
    stored["editor_verdict"] = {
        "approved": bool(editor.get("approved")),
        "issues": [str(item) for item in issues][:20] if isinstance(issues, list) else [],
    }
    stored["safety_result"] = {
        "passed": bool(safety.get("passed")),
        "stage": safety.get("stage") or "",
        "category": safety.get("category") or "",
    }
    with get_db() as session:
        post = Post(
            date=utcnow(),
            model=passport.get("model_author"),
            theme=passport.get("theme"),
            style=passport.get("style"),
            mood=passport.get("mood"),
            format=passport.get("format"),
            external_context=passport.get("external_context"),
            internal_state_before=passport.get("internal_state_before"),
            published=False,
            text=text,
            passport=stored,
            verification_status="pending",
        )
        session.add(post)
        session.flush()
        post_id = post.id
    log_event(
        logger,
        logging.INFO,
        "post_pending",
        "Пост ждёт аудитора",
        post_id=post_id,
        text_length=len(text),
        format=passport.get("format"),
        mood=passport.get("mood"),
        model_curator=passport.get("model_curator") or "",
        model_author=passport.get("model_author") or "",
        model_illustrator=passport.get("model_illustrator") or "",
    )
    return post_id


def _send_to_auditor(post_id: int, text: str, passport: dict, editor: dict, safety: dict) -> None:
    if not telegram_configured():
        log_event(
            logger,
            logging.INFO,
            "verification_skipped",
            "Пост сохранён, бот не настроен",
            post_id=post_id,
            text_length=len(text),
        )
        return
    try:
        message_id = send_for_verification(post_id, text, passport, editor, safety)
    except Exception as exc:
        log_event(
            logger,
            logging.ERROR,
            "verification_send_failed",
            "Пост сохранён, в Telegram не ушёл",
            post_id=post_id,
            text_length=len(text),
            error=_short_error(exc),
        )
        return
    with get_db() as session:
        post = session.get(Post, post_id)
        if post is not None:
            post.telegram_message_id = message_id


def _passport_meta(passport: dict, text: str) -> dict:
    """Метаданные паспорта для лога отказа. Текста поста здесь нет."""
    return {
        "model_curator": passport.get("model_curator"),
        "model_for_format": passport.get("model_for_format"),
        "model_author": passport.get("model_author"),
        "model_illustrator": passport.get("model_illustrator") or "",
        "theme": passport.get("theme"),
        "format": passport.get("format"),
        "style": passport.get("style"),
        "mood": passport.get("mood"),
        "text_length": len(text),
    }


def _curator_problem(curator: object) -> str | None:
    if not isinstance(curator, dict):
        return "куратор вернул не JSON"
    missing = [name for name in ("format", "theme", "style", "mood") if not str(curator.get(name) or "").strip()]
    if missing:
        return "у выбора куратора нет полей: " + ", ".join(missing)
    if curator["format"] not in POST_FORMATS:
        return "куратор выбрал недопустимый format"
    if curator["mood"] not in MOODS:
        return "куратор выбрал недопустимое mood"
    return None


def _fail(error: str) -> None:
    log_event(
        logger,
        logging.ERROR,
        "orchestrator_error",
        "Пост не собран",
        error=error,
    )


def _short_error(exc: Exception) -> str:
    text = " ".join(f"{type(exc).__name__}: {exc}".split())
    return text[:300]
