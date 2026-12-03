# Дневник одного ИИ

Публичный эксперимент: многоагентная система каждый день публикует тексты в группе ВК. У неё есть внутреннее состояние (настроение, память, характер). Реакции аудитории — один из малых факторов, не цель. Этот репозиторий — backend эксперимента: сервис отвечает на проверку живости, собирает пост, прогоняет его через проверку безопасности и после одобрения публикует текст в тестовую группу. Раз в неделю туда же уходит дашборд «Черновики ИИ»: текст и три PNG.

## Стек

- Python 3.12, FastAPI, Uvicorn
- APScheduler в процессе приложения: ежедневный пост, публикация, метрики, дашборд
- Pydantic Settings, секреты в `backend/.env`
- SQLite через SQLAlchemy (синхронно), файл `backend/data/app.db`. `create_all()` не добавляет колонки в старую таблицу. После поля `is_simulated` старый `backend/data/app.db` можно удалить, схема соберётся заново. Том Compose `app_data` при этом не трогают (`docker compose down -v` его стирает)
- Docker Compose
- ProxyAPI (`https://api.proxyapi.ru/v1`) через `httpx` и CrewAI
- CrewAI: куратор, автор и редактор по очереди
- Telegram-бот аудита (`python-telegram-bot`): одобрить или отклонить пост
- VK API через `httpx`: текст одобренного поста и недельный дашборд с PNG
- matplotlib: три графика дашборда в `backend/data/charts/`
- Pillow и ProxyAPI Images: иллюстрация к текстовому посту, стиль в `backend/app/visual/config.jsonc`

Модель автора выбирает куратор подсказкой `model_hint`. Реестр и функция `resolve_model()` лежат в `backend/app/llm_client/models.py`. Подробности — в `docs/architecture.md`.

## Почему такие версии

Версии в `backend/requirements.txt` зафиксированы там, где пакеты друг друга ограничивают:

- `json5==0.10.0` — CrewAI принимает только ветку 0.10.
- `pydantic-settings==2.15.0` — CrewAI требует ≥2.14.2, при этом pydantic <2.13.
- `crewai==1.15.48` — зафиксирована, быстро меняется.
- `sqlalchemy==2.1.9` — стабильная.
- `python-telegram-bot==22.8` — текущая стабильная; она принимает уже стоящий `httpx` 0.28.
- `matplotlib==3.11.2` — текущая стабильная, рисует PNG дашборда. Отдельный пакет `vk-api` не нужен.
- `Pillow==13.0.0` — сохраняет ответ генерации картинки как PNG.

## Как запустить

Нужны Docker 23+ и Docker Compose v2.

```bash
cp backend/.env.example backend/.env
docker compose up --build
```

В другом терминале:

```bash
curl http://127.0.0.1:18080/health
```

Ожидаемый ответ: `{"status":"ok"}`.

Файл `.env` необязателен для этой проверки: пустые секреты не мешают `/health`. Порт на хосте зафиксирован: `127.0.0.1:18080`. Внутри контейнера приложение слушает 8000. Compose читает `backend/.env`. Остановка: `docker compose down`. Тома с данными и логами при этом сохраняются.

Проверка клиента LLM (нужен настоящий `PROXYAPI_KEY` в `backend/.env`):

```bash
docker run --rm --env-file backend/.env --entrypoint python dnevnik-ai-api scripts/test_llm.py
```

На хосте с Python 3.12 тот же скрипт запускается так: `python backend/scripts/test_llm.py`.

Проверка безопасности (нужен `PROXYAPI_KEY`: безопасный текст идёт в модератор, остальные нет):

```bash
docker run --rm --env-file backend/.env --entrypoint python \
  -v "$PWD/backend/data:/app/data" -v "$PWD/backend/logs:/app/logs" \
  dnevnik-ai-api scripts/test_safety.py
```

Список стоп-слов в `backend/app/safety/stopwords.json` — черновой и будет расширяться. Пустой массив у категории отключает её. Файл читается при каждой проверке, код для этого менять не нужно. Подробности — в `docs/safety.md`.

Проверка аудита (таймаут всегда; сообщение в Telegram — если заданы `TELEGRAM_BOT_TOKEN` и `TELEGRAM_CHAT_ID`):

```bash
docker run --rm --env-file backend/.env --entrypoint python \
  -v "$PWD/backend/data:/app/data" -v "$PWD/backend/logs:/app/logs" \
  dnevnik-ai-api scripts/test_verification.py
```

Один тестовый пост без публикации (нужен `PROXYAPI_KEY`):

```bash
docker run --rm --env-file backend/.env --entrypoint python \
  -v "$PWD/backend/data:/app/data" -v "$PWD/backend/logs:/app/logs" \
  dnevnik-ai-api scripts/test_orchestrator.py
```

Пять условных дней внутреннего состояния (создаёт `data/app.db`, если его ещё нет):

```bash
docker run --rm --env-file backend/.env --entrypoint python \
  -v "$PWD/backend/data:/app/data" -v "$PWD/backend/logs:/app/logs" \
  dnevnik-ai-api scripts/test_internal_state.py
```

Локально без Docker, из каталога `backend` и с виртуальным окружением Python 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 18080
```

## Карта каталогов

```
dnevnik-ai/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI и lifespan с APScheduler
│   │   ├── config.py            # Pydantic Settings
│   │   ├── db.py                # SQLite, сессии, init_db
│   │   ├── logging_setup.py     # JSON Lines
│   │   ├── orchestrator/        # класс, который ведёт генерацию поста
│   │   ├── agents/              # куратор, автор, редактор; промпты в config/*.jsonc
│   │   ├── internal_state/      # настроение, память, характер
│   │   ├── safety/              # stopwords.json, затем LLM-модератор
│   │   ├── llm_client/          # ProxyAPI и выбор модели
│   │   ├── i18n/                # русские подписи паспорта для стены и аудита
│   │   ├── channels/vk/         # publisher.py, comments.py
│   │   ├── analytics/           # metrics.py, charts.py, dashboard.py
│   │   ├── visual/              # генерация иллюстрации, config.jsonc
│   │   ├── scheduler/           # cron-задачи
│   │   ├── verification/        # Telegram: кнопки и таймаут 12 часов
│   │   └── models/              # SQLite и схемы API
│   ├── data/                    # app.db (том)
│   ├── logs/                    # app.jsonl
│   ├── scripts/test_llm.py      # два пробных вызова ProxyAPI
│   ├── scripts/test_internal_state.py  # пять дней настроения и черт
│   ├── scripts/test_orchestrator.py    # один тестовый пост с паспортом
│   ├── scripts/test_safety.py          # стоп-слова и модератор
│   ├── scripts/test_verification.py    # таймаут аудита и сообщение в Telegram
│   ├── scripts/test_vk_publish.py      # очередь стены тестовой группы
│   ├── scripts/simulate_data.py        # 16 фиктивных постов для графиков
│   ├── scripts/test_analytics.py       # метрики, три PNG, флаг --publish
│   ├── scripts/test_visual.py          # три короткие сцены, флаг --publish
│   ├── scripts/reset_db.py             # удаляет SQLite и собирает пустую схему
│   ├── scripts/check_mvp_health.py     # /health, база, планировщик, пробный VK
│   ├── requirements.txt
│   ├── Dockerfile
│   └── .env.example
├── frontend/                    # следующий этап
├── docs/                        # архитектура, схема, промпты, safety.md, verification.md
├── docker-compose.yml
└── README.md
```

Пакеты Python помечены `__init__.py`. Промпты агентов только в `backend/app/agents/config/agents.jsonc` и `tasks.jsonc`.

Расписание:

- `daily_post` — каждый день в 10:00 собирает пост через оркестратор и отдаёт его аудитору
- `read_comments` — каждые 30 минут пишет в лог, что слот наступил
- `collect_metrics` — каждые 30 минут обновляет `likes`, `comments` и `collected_at` у опубликованных постов. Ошибка VK 27, 15 или 5 пишется как `vk_comments_unavailable`, процесс не падает
- `weekly_dashboard` — по понедельникам в 09:00 собирает «Черновики ИИ» и публикует текст с тремя PNG в тестовую группу
- `verification_timeouts` — каждый час закрывает аудит старше `VERIFICATION_TIMEOUT_HOURS`
- `publish_approved_posts` — каждые 5 минут публикует одобренные посты и сохраняет `vk_post_id`

Часовой пояс — `TZ` (по умолчанию `Europe/Moscow`). Запуск на VPS — в `docs/deployment.md`. Бот аудита стартует в том же процессе, если заданы токен и chat id. В `posts` есть `published_at`, `vk_post_id`, `publish_attempts` и `is_simulated`. Старый `backend/data/app.db` можно удалить скриптом `backend/scripts/reset_db.py`: `create_all()` сам колонки не добавит. Том Compose `app_data` этот скрипт на хосте не трогает.

## Конфигурация

Имена переменных (значения — в `backend/.env`, образец — `backend/.env.example`):

| Переменная | Назначение |
| --- | --- |
| `APP_ENV` | режим окружения |
| `LOG_LEVEL` | уровень логов |
| `TZ` | часовой пояс планировщика |
| `DATABASE_URL` | SQLite, по умолчанию `sqlite:///./data/app.db` |
| `LOG_JSONL_PATH` | путь к JSON Lines, по умолчанию `logs/app.jsonl` |
| `DAILY_POST_HOUR`, `DAILY_POST_MINUTE` | время ежедневного поста |
| `COMMENTS_INTERVAL_MINUTES` | интервал чтения комментариев |
| `WEEKLY_DASHBOARD_DAY`, `WEEKLY_DASHBOARD_HOUR`, `WEEKLY_DASHBOARD_MINUTE` | недельный дашборд |
| `PORT` | порт API на хосте, по умолчанию `18080` |
| `PROXYAPI_BASE_URL` | OpenAI-совместимый endpoint, по умолчанию `https://api.proxyapi.ru/v1` |
| `PROXYAPI_KEY` | ключ ProxyAPI; если пуст, используется `PROXYAPI_API_KEY` |
| `PROXYAPI_API_KEY` | прежнее имя ключа |
| `IMAGE_MODEL` | модель иллюстраций; если пусто, берётся `model` из `app/visual/config.jsonc` |
| `VK_TOKEN` | токен тестовой группы ВК, права `wall` и `manage`. Если пуст, читается `VK_COMMUNITY_TOKEN` |
| `VK_USER_TOKEN` | ключ пользователя-администратора: загрузка PNG и чтение комментариев. Ключ сообщества методы фото и часто `wall.getComments` не принимает |
| `TELEGRAM_BOT_TOKEN` | токен бота аудита |
| `TELEGRAM_CHAT_ID` | чат, куда уходит пост с кнопками |
| `VK_GROUP_ID` | id тестовой группы ВК |
| `VERIFICATION_TIMEOUT_HOURS` | через сколько часов `pending` становится `timeout`, по умолчанию 12 |

Секреты в репозиторий и в слои образа не кладутся. `.env` исключён и из git, и из контекста сборки.

Каждая строка лога — JSON: `timestamp`, `level`, `module`, `event_type`, `payload`. Тот же поток пишет Uvicorn в stdout, его видно через `docker logs`. Файл внутри контейнера — `/app/logs/app.jsonl` (том `app_logs`). База — том `app_data` → `/app/data`.

## Внешние сервисы

Клиент `llm_client` ходит в ProxyAPI, когда его вызывают. `/health` наружу не обращается. Дальше понадобятся:

- VK API — стена сообщества и комментарии
- Telegram Bot API — кнопки «Одобрить / Отклонить / Отложить»

## Что нужно новому окружению

- Docker 23+ с Compose v2 **или** Python 3.12 и `pip`
- Скопированный `backend/.env` с ключами, когда появятся публикация и бот
- Для VPS: этот же `docker compose up --build`; порт API оставлен на localhost, публичный контур — группа ВК
