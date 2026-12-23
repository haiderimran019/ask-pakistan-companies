# Pipeline image: the `apc` CLI plus Tesseract for OCR. Reused by Airflow tasks (Milestone 4).
# Build:  docker compose build pipeline
# Run:    docker compose run --rm pipeline parse --ticker KOHC
FROM python:3.12-slim-trixie

RUN apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first (cached layer), then the project.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY alembic.ini ./
COPY infra/migrations ./infra/migrations
RUN uv sync --locked --no-dev

RUN useradd --uid 10001 --no-create-home apc
USER 10001
ENTRYPOINT ["apc"]
