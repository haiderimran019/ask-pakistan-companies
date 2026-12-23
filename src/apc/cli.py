"""Command-line entry point: `apc <command>`. Every pipeline stage can run without Airflow."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from apc import __version__

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BLOCKED = 3  # a download was refused: a human must supply the file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="apc", description=__doc__)
    parser.add_argument("--version", action="version", version=f"apc {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("db-upgrade", help="apply database migrations")

    sub.add_parser("manifest-validate", help="validate data/companies.csv and data/manifest.csv")

    ing = sub.add_parser("ingest", help="download manifest PDFs and register documents")
    ing.add_argument("--ticker", action="append", help="limit to ticker (repeatable)")
    ing.add_argument("--fiscal-year", type=int, action="append", help="limit to year (repeatable)")
    ing.add_argument("--refresh", action="store_true", help="re-fetch to detect changed files")
    ing.add_argument(
        "--continue-on-block",
        action="store_true",
        help="record blocked downloads and keep going (default: stop at the first block)",
    )

    f = sub.add_parser("ingest-file", help="register a PDF a human supplied (blocked download)")
    f.add_argument("--ticker", required=True)
    f.add_argument("--fiscal-year", type=int, required=True)
    f.add_argument("--path", type=Path, required=True)
    f.add_argument(
        "--skip-identity-check",
        action="store_true",
        help="register even if the cover pages cannot confirm company and year (scanned PDFs)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.command is None:
        return EXIT_OK
    handler = {
        "db-upgrade": _cmd_db_upgrade,
        "manifest-validate": _cmd_manifest_validate,
        "ingest": _cmd_ingest,
        "ingest-file": _cmd_ingest_file,
    }[args.command]
    return handler(args)


def _cmd_db_upgrade(args: argparse.Namespace) -> int:
    from alembic import command
    from alembic.config import Config

    from apc.config import REPO_ROOT

    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
    return EXIT_OK


def _load_validated():
    from apc.config import get_settings
    from apc.manifest import load_companies, load_manifest, validate_manifest

    s = get_settings()
    companies = load_companies(s.companies_path)
    rows = load_manifest(s.manifest_path)
    validate_manifest(rows, companies)
    return s, companies, rows


def _cmd_manifest_validate(args: argparse.Namespace) -> int:
    from apc.manifest import ManifestError

    try:
        _, companies, rows = _load_validated()
    except ManifestError as e:
        print(e, file=sys.stderr)
        return EXIT_FAILED
    print(f"ok: {len(companies)} companies, {len(rows)} manifest rows")
    return EXIT_OK


def _cmd_ingest(args: argparse.Namespace) -> int:
    from apc.db import connect
    from apc.ingest.http import PoliteClient
    from apc.ingest.service import Outcome, ingest_row, sync_companies
    from apc.manifest import write_manifest
    from apc.storage import ObjectStore

    s, companies, rows = _load_validated()
    selected = [
        r
        for r in rows
        if (not args.ticker or r.ticker in args.ticker)
        and (not args.fiscal_year or r.fiscal_year in args.fiscal_year)
    ]
    store = ObjectStore.from_settings(s)
    store.ensure_bucket()
    by_key = {r.key: r for r in rows}
    counts: dict[str, int] = {}
    blocked = []
    with (
        connect(s) as conn,
        PoliteClient(
            s.http_user_agent,
            min_interval=s.http_min_interval_seconds,
            timeout=s.http_timeout_seconds,
            max_attempts=s.http_max_attempts,
            max_bytes=s.http_max_bytes,
        ) as client,
    ):
        sync_companies(conn, companies)
        conn.commit()
        for row in selected:
            result = ingest_row(
                row,
                companies[row.ticker],
                conn=conn,
                store=store,
                client=client,
                refresh=args.refresh,
            )
            by_key[row.key] = result.row
            write_manifest(s.manifest_path, by_key.values())  # save progress after every file
            counts[result.outcome.value] = counts.get(result.outcome.value, 0) + 1
            print(
                f"{row.ticker} FY{row.fiscal_year}: {result.outcome.value}"
                + (f" ({result.reason})" if result.reason else "")
            )
            if result.outcome == Outcome.BLOCKED:
                blocked.append(row)
                if not args.continue_on_block:
                    break
    print("summary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing to do")
    if blocked:
        print("\nBLOCKED: please download these files manually and run `apc ingest-file`:")
        for r in blocked:
            print(f"  {r.ticker} FY{r.fiscal_year}: {r.source_url}")
        return EXIT_BLOCKED
    return EXIT_FAILED if counts.get(Outcome.FAILED.value) else EXIT_OK


def _cmd_ingest_file(args: argparse.Namespace) -> int:
    from apc.db import connect
    from apc.ingest.service import ingest_local_file, sync_companies
    from apc.manifest import write_manifest
    from apc.storage import ObjectStore

    s, companies, rows = _load_validated()
    by_key = {r.key: r for r in rows}
    matches = [r for r in rows if r.ticker == args.ticker and r.fiscal_year == args.fiscal_year]
    if not matches:
        print(
            "no manifest row for that ticker/year; add it to data/manifest.csv first",
            file=sys.stderr,
        )
        return EXIT_FAILED
    store = ObjectStore.from_settings(s)
    store.ensure_bucket()
    with connect(s) as conn:
        sync_companies(conn, companies)
        conn.commit()
        result = ingest_local_file(
            matches[0],
            companies[args.ticker],
            args.path,
            conn=conn,
            store=store,
            skip_identity=args.skip_identity_check,
        )
    by_key[result.row.key] = result.row
    write_manifest(s.manifest_path, by_key.values())
    print(f"{args.ticker} FY{args.fiscal_year}: {result.outcome.value}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
