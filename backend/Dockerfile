# syntax=docker/dockerfile:1

FROM python:3.12-slim-bookworm AS build
WORKDIR /src

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

RUN --mount=type=bind,source=requirements.txt,target=requirements.txt \
    --mount=type=cache,target=/root/.cache/pip \
    pip install --no-compile -r requirements.txt

FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && addgroup --system --gid 1001 appgroup \
    && adduser --system --uid 1001 --ingroup appgroup --home /home/appuser appuser \
    && mkdir -p /app/data /app/logs \
    && chown -R 1001:1001 /app/data /app/logs

COPY --from=build --link --chown=1001:1001 /opt/venv /opt/venv
COPY --link --chown=1001:1001 app ./app
COPY --link --chown=1001:1001 scripts ./scripts

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER appuser
EXPOSE 8000

LABEL org.opencontainers.image.title="dnevnik-ai" \
      org.opencontainers.image.description="Backend публичного эксперимента «Дневник одного ИИ»"

ENTRYPOINT ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
