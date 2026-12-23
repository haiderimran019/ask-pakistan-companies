"""Postgres access helpers (psycopg 3). SQL is written by hand and always parameterized."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

from apc.config import Settings


@contextmanager
def connect(settings: Settings) -> Iterator[psycopg.Connection[dict[str, Any]]]:
    with psycopg.connect(settings.psycopg_conninfo, row_factory=dict_row, connect_timeout=10) as c:
        yield c


def start_run(
    conn: psycopg.Connection,
    stage: str,
    *,
    subject: str | None = None,
    document_id: str | None = None,
    dag_run_id: str | None = None,
    git_sha: str | None = None,
) -> str:
    # A run left 'running' by a killed process would otherwise stay open forever.
    conn.execute(
        """UPDATE ops.pipeline_run
              SET status = 'failed', finished_at = now(),
                  error = 'abandoned: superseded by a new run'
            WHERE stage = %s AND status = 'running'
              AND (subject IS NOT DISTINCT FROM %s) AND (document_id IS NOT DISTINCT FROM %s)""",
        (stage, subject, document_id),
    )
    row = conn.execute(
        """INSERT INTO ops.pipeline_run (stage, subject, document_id, dag_run_id, git_sha)
           VALUES (%s, %s, %s, %s, %s) RETURNING run_id""",
        (stage, subject, document_id, dag_run_id, git_sha),
    ).fetchone()
    return str(row["run_id"])


def finish_run(
    conn: psycopg.Connection,
    run_id: str,
    status: str,
    *,
    detail: dict[str, Any] | None = None,
    error: str | None = None,
    document_id: str | None = None,
) -> None:
    conn.execute(
        """UPDATE ops.pipeline_run
              SET finished_at = now(), status = %s, detail = %s::jsonb, error = %s,
                  document_id = COALESCE(%s, document_id)
            WHERE run_id = %s""",
        (status, json.dumps(detail or {}, default=str), error, document_id, run_id),
    )


def quarantine(
    conn: psycopg.Connection,
    *,
    stage: str,
    subject: str,
    reason_code: str,
    detail: str,
    document_id: str | None = None,
) -> None:
    """Record a failure. Idempotent: an identical open item is bumped, not duplicated."""
    conn.execute(
        """INSERT INTO ops.quarantine (stage, subject, document_id, reason_code, detail)
           VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (stage, subject, reason_code) WHERE resolved_at IS NULL
           DO UPDATE SET last_seen_at = now(),
                         seen_count = ops.quarantine.seen_count + 1,
                         detail = EXCLUDED.detail""",
        (stage, subject, document_id, reason_code, detail),
    )


def resolve_quarantine(
    conn: psycopg.Connection,
    *,
    stage: str,
    subject: str,
    resolution: str,
    reason_code: str | None = None,
) -> int:
    """Close open quarantine rows for a subject (only `reason_code`'s row, if given)."""
    cur = conn.execute(
        """UPDATE ops.quarantine SET resolved_at = now(), resolution = %s
            WHERE stage = %s AND subject = %s AND resolved_at IS NULL
              AND (%s::text IS NULL OR reason_code = %s::text)""",
        (resolution, stage, subject, reason_code, reason_code),
    )
    return cur.rowcount


API_ROLES = ("apc_reader", "apc_api")


def set_role_passwords(conn: psycopg.Connection, passwords: dict[str, str]) -> list[str]:
    """Set login for the API roles created by migration 0008. A role whose password is not
    configured is set NOLOGIN with no password, so removing a password from the settings
    actually revokes access rather than leaving the old one working. Returns the roles that
    can log in."""
    from psycopg import sql

    changed = []
    for role, password in passwords.items():
        if role not in API_ROLES:
            raise ValueError(f"not an API role: {role}")
        if not password:
            conn.execute(
                sql.SQL("ALTER ROLE {} NOLOGIN PASSWORD NULL").format(sql.Identifier(role))
            )
            continue
        conn.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password)
            )
        )
        changed.append(role)
    return changed
