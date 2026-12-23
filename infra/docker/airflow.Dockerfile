# Airflow 3 (LocalExecutor) plus the pipeline in its own virtualenv.
# Airflow's environment gets only providers, pinned with Airflow's constraints; the pipeline
# venv is built from uv.lock, so neither can break the other's dependencies.
FROM apache/airflow:slim-3.4.1-python3.12

USER root
RUN apt-get -o Acquire::Retries=5 update \
 && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
RUN mkdir -p /opt/apc /opt/apc-venv && chown -R airflow:root /opt/apc /opt/apc-venv

USER airflow
RUN pip install --no-cache-dir \
      "apache-airflow==3.4.1" \
      apache-airflow-providers-postgres \
      apache-airflow-providers-standard \
      --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.1/constraints-3.12.txt"

WORKDIR /opt/apc
ENV UV_PROJECT_ENVIRONMENT=/opt/apc-venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --chown=airflow:root pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --group dbt --no-install-project
COPY --chown=airflow:root src ./src
COPY --chown=airflow:root alembic.ini ./
COPY --chown=airflow:root infra/migrations ./infra/migrations
COPY --chown=airflow:root dbt ./dbt
RUN uv sync --locked --no-dev --group dbt
ENV APC_PYTHON=/opt/apc-venv/bin/python \
    PATH="/opt/apc-venv/bin:${PATH}"
WORKDIR /opt/airflow
