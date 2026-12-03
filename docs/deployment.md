# Запуск на VPS

Система живёт в Docker Compose: API, планировщик, бот аудита и SQLite в одном контейнере. Пост сам уходит аудитору в 10:00. На стену он попадает после кнопки «Одобрить». Раз в 30 минут собираются лайки и число комментариев. По понедельникам в 09:00 выходит дашборд.

Это не обход ограничений VK. Если комментарии или лайки недоступны (коды 27, 15, 5), в лог пишется `vk_comments_unavailable`, сбор этого поста пропускается, процесс не падает.

## Что скопировать

На сервер нужен каталог проекта: `docker-compose.yml`, `backend/` (код, `Dockerfile`, `requirements.txt`, `.env`). Каталог `.git` не обязателен. Секреты лежат только в `backend/.env`, его не кладут в образ.

```bash
rsync -a --exclude '.git' --exclude 'backend/data' --exclude 'backend/logs' \
  ./ user@vps:~/dnevnik-ai/
```

На VPS нужны Docker 23+ и Docker Compose v2.

## Окружение

Скопируйте `backend/.env.example` в `backend/.env` и заполните значения. В репозиторий их не пишут.

| Имя | Зачем |
| --- | --- |
| `PROXYAPI_KEY` | генерация текста и картинки |
| `VK_TOKEN` | токен сообщества: `wall.post` от имени группы |
| `VK_USER_TOKEN` | токен пользователя-администратора: загрузка фото и чтение комментариев. Если пуст, комментарии пробуют `VK_TOKEN` |
| `VK_GROUP_ID` | id тестовой группы, без минуса |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | аудит. Без них пост сохранится, но кнопку нажать негде |
| `DATABASE_URL` | `sqlite:///./data/app.db` |
| `TZ` | `Europe/Moscow` |
| `DAILY_POST_HOUR`, `DAILY_POST_MINUTE` | время ежедневного поста |

`VK_TOKEN` публикует текст. `VK_USER_TOKEN` нужен для фотографий и для `wall.getComments` / `likes.getList`, когда ключ сообщества эти методы не принимает.

## Чистая база

Графики первого прогона должны смотреть на живые посты. Файл на хосте и том Compose — разные копии. Перед первым запуском на VPS том ещё пуст. Если стек уже работал и базу надо обнулить:

```bash
docker compose down
docker volume rm dnevnik-ai_app_data
```

Имя тома смотрите в `docker volume ls`. `docker compose down -v` удалит и логи.

Скрипт ниже чистит файл из `DATABASE_URL` того процесса, где он запущен. На хосте это `backend/data/app.db`. В контейнере — файл внутри тома.

```bash
docker run --rm --env-file backend/.env --entrypoint python \
  -v "$PWD/backend/data:/app/data" \
  dnevnik-ai-api scripts/reset_db.py
```

Ожидаемая строка: `БД очищена`.

## Старт

```bash
cd ~/dnevnik-ai
docker compose up -d --build
```

У сервиса `api` стоит `restart: unless-stopped`: после перезагрузки VPS контейнер поднимается сам. Снаружи API слушает `127.0.0.1:18080`. Порт 8000 на хосте не занимается: он уже занят другим проектом, а внутри контейнера приложение по-прежнему слушает 8000. Секреты — `backend/.env`. На этом VPS это `/root/My_project/dnevnik-ai/backend/.env`. SQLite — том `app_data`, журнал — том `app_logs`.

Проверка:

```bash
curl http://127.0.0.1:18080/health
docker compose exec api python scripts/check_mvp_health.py
```

`/health` отвечает `{"status":"ok"}`. Скрипт дополнительно смотрит, что база открывается, в логе есть `scheduler_started` с задачами `daily_post` и `collect_metrics`, а пробный вызов VK не вернул отказ авторизации.

Журнал:

```bash
docker compose logs -f api
```

В JSON-строке `scheduler_started` должны быть `daily_post`, `collect_metrics`, `publish_approved_posts`, `weekly_dashboard`. Сразу после старта один раз пишется `metrics_collected`: на пустой базе `updated=0`.

Полные тексты постов в этот журнал не пишутся.

## Неделя

Каждый день в 10:00 задача `daily_post` вызывает оркестратор. Пост приходит в Telegram. После «Одобрить» задача `publish_approved_posts` (каждые 5 минут) ставит его на стену и запоминает `vk_post_id`. `collect_metrics` каждые 30 минут пишет в `posts.metrics` поля `likes`, `comments` и `collected_at`. В понедельник в 09:00 выходит дашборд по этим постам. Фиктивные посты сюда не подмешиваются: у них был бы флаг `is_simulated`.

Остановка без удаления данных: `docker compose down`.
