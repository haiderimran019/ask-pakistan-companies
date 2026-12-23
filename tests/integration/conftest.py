"""Fixtures for tests that need the Docker stack (Postgres + MinIO).

Each test session gets its own throwaway database and bucket, so the real `apc` database and
bucket are never touched. If the stack is not running, these tests are skipped locally; CI
starts the stack, so there they always run.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from apc.config import REPO_ROOT, Settings
from apc.storage import ObjectStore

pytestmark = pytest.mark.integration


def _base_settings() -> Settings:
    return Settings()


@pytest.fixture(scope="session")
def pg_settings() -> Iterator[Settings]:
    base = _base_settings()
    try:
        admin = psycopg.connect(base.psycopg_conninfo, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as e:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Postgres not reachable ({e}); run `docker compose up -d`")
    name = f"apc_test_{uuid.uuid4().hex[:8]}"
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield base.model_copy(update={"postgres_db": name})
    finally:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


def alembic_config(settings: Settings) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = settings.database_url
    return cfg


@pytest.fixture(scope="session")
def migrated(pg_settings: Settings) -> Settings:
    command.upgrade(alembic_config(pg_settings), "head")
    return pg_settings


@pytest.fixture
def conn(migrated: Settings) -> Iterator[psycopg.Connection]:
    from apc.db import connect

    with connect(migrated) as c:
        yield c
        c.rollback()
        # Each test starts from empty tables.
        c.execute(
            "TRUNCATE ops.quarantine, ops.pipeline_run, ops.source_document, ops.company "
            "RESTART IDENTITY CASCADE"
        )
        c.commit()


@pytest.fixture
def store() -> Iterator[ObjectStore]:
    base = _base_settings()
    bucket = f"apc-test-{uuid.uuid4().hex[:8]}"
    s = ObjectStore.from_settings(base.model_copy(update={"s3_bucket": bucket}))
    try:
        s.ensure_bucket()
    except Exception as e:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"object store not reachable ({e}); run `docker compose up -d`")
    yield s
    client = s._s3
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            client.delete_object(Bucket=bucket, Key=obj["Key"])
    client.delete_bucket(Bucket=bucket)
