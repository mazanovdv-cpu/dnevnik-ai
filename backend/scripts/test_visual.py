"""Три короткие иллюстрации через ProxyAPI. Публикация — только с флагом --publish."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.channels.vk.publisher import VKPublisher  # noqa: E402
from app.config import settings  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402
from app.visual.generator import ImageGenerator  # noqa: E402


def main() -> int:
    log_path = Path(settings.log_jsonl_path)
    if not log_path.is_absolute():
        log_path = BACKEND_ROOT / log_path
    configure_logging(settings.log_level, str(log_path))
    offset = len(log_path.read_text(encoding="utf-8").splitlines()) if log_path.exists() else 0
    scenes = ("Дождь", "Окно", "Чай")
    saved: list[Path] = []
    for scene in scenes:
        path = Path(ImageGenerator().generate(scene))
        size = path.stat().st_size
        if not path.is_file() or size < 1000:
            print(f"картинка не сохранилась: {scene}", file=sys.stderr)
            return 1
        saved.append(path)
        print(f"scene_words={len(scene.split())} path={path} bytes={size}")
    events = []
    if log_path.exists():
        events = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()[offset:]
            if line.strip()
        ]
    generated = [item for item in events if item.get("event_type") == "image_generated" and item["payload"].get("success")]
    if len(generated) < len(scenes):
        print("нет лога image_generated на каждую картинку", file=sys.stderr)
        return 1
    dumped = json.dumps(generated, ensure_ascii=False)
    if any(scene in dumped for scene in scenes) or "pencil sketch" in dumped:
        print("в лог попал промт", file=sys.stderr)
        return 1
    print(f"model={generated[-1]['payload'].get('model')}")
    if "--publish" not in sys.argv:
        return 0
    path = saved[-1]
    passport = {
        "model_for_format": "openai/gpt-4o-mini",
        "format": "sketch",
        "mood": "coziness",
        "external_context": {"weather": "облачно, +5", "news": "—", "weekday": "вторник"},
    }
    result = VKPublisher.from_settings().publish_with_illustration(
        "Утром за окном шёл тихий дождь. Я налил чай и смотрел, как капли собираются на стекле.",
        passport,
        str(path),
    )
    print(f"url={result['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
