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
        "--recheck-quarantined",
        action="store_true",
        help="re-run the identity check on bytes already kept in quarantine before downloading",
    )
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

    pa = sub.add_parser("parse", help="extract words and boxes from registered documents")
    _add_document_selector(pa)
    pa.add_argument("--no-ocr", action="store_true", help="never run OCR (pages are quarantined)")

    ex = sub.add_parser("extract", help="find statements and extract metric candidates")
    _add_document_selector(ex)
    ex.add_argument("--no-llm", action="store_true", help="rules only; no LLM fallback")

    va = sub.add_parser("validate", help="run validation checks and set candidate statuses")
    va.add_argument("--ticker", action="append", help="limit to ticker (repeatable)")

    ix = sub.add_parser("index", help="embed narrative report text into pgvector")
    ix.add_argument("--ticker", action="append", help="limit to ticker (repeatable)")
    ix.add_argument("--fiscal-year", type=int, action="append", help="limit to year (repeatable)")
    ix.add_argument("--document", help="index one document id")

    rv = sub.add_parser("review", help="list or decide candidates flagged for human review")
    rv_sub = rv.add_subparsers(dest="review_command", required=True)
    rl = rv_sub.add_parser("list", help="flagged candidates (values hidden by default)")
    rl.add_argument("--ticker", action="append")
    rl.add_argument(
        "--show-values",
        action="store_true",
        help="show printed values (hidden so gold labelling stays unbiased)",
    )
    for name in ("approve", "reject"):
        d = rv_sub.add_parser(name, help=f"{name} one candidate after checking the PDF page")
        d.add_argument("candidate_id", type=int)
        d.add_argument("--note", required=True, help="what you checked on the page")
        d.add_argument("--reviewer", default=None, help="defaults to the OS user name")
    ev = sub.add_parser("eval", help="score facts and test questions (no predicted values shown)")
    ev.add_argument("--split", choices=["dev", "heldout"], default="dev")
    ev.add_argument("--final", action="store_true", help="required for the held-out split")
    ev.add_argument("--again", metavar="REASON", help="re-run held-out; the reason is logged")
    ev.add_argument("--save-baseline", action="store_true", help="also write baseline-<split>.json")
    ev.add_argument("--no-llm", action="store_true", help="rules only (narrative questions fail)")
    sn = sub.add_parser(
        "snapshot", help="build the dashboard's JSON snapshot from the PDFs (no database)"
    )
    sn.add_argument("--out", type=Path, default=Path("apps/web/src/data/snapshot.json"))
    sn.add_argument(
        "--workers", type=int, default=0, help="parse processes (default: CPU count minus one)"
    )
    return parser


def _add_document_selector(p: argparse.ArgumentParser) -> None:
    p.add_argument("--document", action="append", help="document id (repeatable)")
    p.add_argument("--ticker", action="append", help="limit to ticker (repeatable)")
    p.add_argument("--fiscal-year", type=int, action="append", help="limit to year (repeatable)")


def _select_documents(conn, args: argparse.Namespace) -> list[dict]:
    """Current (non-superseded) documents matching --document/--ticker/--fiscal-year."""
    return conn.execute(
        """SELECT d.document_id::text AS document_id, c.ticker, d.fiscal_year
             FROM ops.source_document d JOIN ops.company c USING (company_id)
            WHERE d.status <> 'superseded'
              AND (%(docs)s::text[] IS NULL OR d.document_id::text = ANY(%(docs)s))
              AND (%(tickers)s::text[] IS NULL OR c.ticker = ANY(%(tickers)s))
              AND (%(years)s::int[] IS NULL OR d.fiscal_year = ANY(%(years)s))
            ORDER BY c.ticker, d.fiscal_year""",
        {"docs": args.document, "tickers": args.ticker, "years": args.fiscal_year},
    ).fetchall()


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # progress shows up even when piped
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
        "parse": _cmd_parse,
        "extract": _cmd_extract,
        "validate": _cmd_validate,
        "index": _cmd_index,
        "review": _cmd_review,
        "eval": _cmd_eval,
        "snapshot": _cmd_snapshot,
    }[args.command]
    return handler(args)


def _cmd_db_upgrade(args: argparse.Namespace) -> int:
    from alembic import command
    from alembic.config import Config

    from apc.config import REPO_ROOT

    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")

    from apc.config import get_settings
    from apc.db import connect, set_role_passwords

    s = get_settings()
    with connect(s) as conn:
        enabled = set_role_passwords(
            conn,
            {
                s.api_reader_user: s.api_reader_password.get_secret_value(),
                s.api_writer_user: s.api_writer_password.get_secret_value(),
            },
        )
    print(f"API roles with login: {', '.join(enabled) or 'none (set API_*_PASSWORD)'}")
    return EXIT_OK


def _load_validated():
    from apc.config import get_settings
    from apc.manifest import load_companies, load_manifest, validate_manifest

    s = get_settings()
    companies = load_companies(s.companies_path)
    rows = load_manifest(s.manifest_path)
    validate_manifest(rows, companies)
    return s, companies, rows


def _cover_ocr():
    """OCR for scanned report covers in the identity check, if Tesseract is installed."""
    from apc.parse.ocr import tesseract_available, tesseract_cover_text

    return tesseract_cover_text if tesseract_available() else None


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
    from apc.ingest.service import Outcome, ingest_row, recheck_quarantined, sync_companies
    from apc.manifest import ManifestStatus, write_manifest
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
    cover_ocr = _cover_ocr()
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
            deadline_seconds=s.http_deadline_seconds,
        ) as client,
    ):
        sync_companies(conn, companies)
        conn.commit()
        for row in selected:
            result = None
            if args.recheck_quarantined and row.status != ManifestStatus.INGESTED:
                result = recheck_quarantined(
                    row, companies[row.ticker], conn=conn, store=store, cover_ocr=cover_ocr
                )
            if result is None:
                result = ingest_row(
                    row,
                    companies[row.ticker],
                    conn=conn,
                    store=store,
                    client=client,
                    refresh=args.refresh,
                    cover_ocr=cover_ocr,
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
            cover_ocr=_cover_ocr(),
        )
    by_key[result.row.key] = result.row
    write_manifest(s.manifest_path, by_key.values())
    print(f"{args.ticker} FY{args.fiscal_year}: {result.outcome.value}")
    return EXIT_OK


def _cmd_parse(args: argparse.Namespace) -> int:
    from apc.config import get_settings
    from apc.db import connect
    from apc.parse.ocr import tesseract_available, tesseract_ocr
    from apc.parse.service import parse_document
    from apc.storage import ObjectStore

    s = get_settings()
    store = ObjectStore.from_settings(s)
    ocr = None if args.no_ocr or not tesseract_available() else tesseract_ocr
    if ocr is None and not args.no_ocr:
        print("note: tesseract not found; pages needing OCR will be quarantined", file=sys.stderr)
    failed = 0
    with connect(s) as conn:
        docs = _select_documents(conn, args)
        if not docs:
            print("no matching documents", file=sys.stderr)
            return EXIT_FAILED
        for d in docs:
            try:
                r = parse_document(d["document_id"], conn=conn, store=store, ocr=ocr)
                print(
                    f"{d['ticker']} FY{d['fiscal_year']}: {r.pages} pages "
                    f"(native {r.native}, ocr {r.ocr}, missing {r.missing})"
                )
            except Exception as e:
                failed += 1
                print(f"{d['ticker']} FY{d['fiscal_year']}: FAILED {e}", file=sys.stderr)
    return EXIT_FAILED if failed else EXIT_OK


def _cmd_extract(args: argparse.Namespace) -> int:
    from apc.config import get_settings
    from apc.db import connect
    from apc.extract.service import extract_document
    from apc.storage import ObjectStore

    s = get_settings()
    store = ObjectStore.from_settings(s)
    fallback, ledger = None, None
    if not args.no_llm and s.llm_provider != "disabled":
        from apc.extract.fallback import make_llm_fallback
        from apc.llm.client import OpenAICompatibleClient, PostgresLedger

        ledger = PostgresLedger(s.psycopg_conninfo)
        fallback = make_llm_fallback(OpenAICompatibleClient.from_settings(s, ledger))
    failed = 0
    with connect(s) as conn:
        docs = list(_select_documents(conn, args))
        if not docs:
            print("no matching documents", file=sys.stderr)
            return EXIT_FAILED
        for d in docs:
            try:
                r = extract_document(d["document_id"], conn=conn, store=store, fallback=fallback)
                print(
                    f"{d['ticker']} FY{d['fiscal_year']}: {r.candidates} candidates "
                    f"{r.by_method}; needs review {r.needs_review}; missing {r.missing or '-'}"
                )
            except Exception as e:
                failed += 1
                print(f"{d['ticker']} FY{d['fiscal_year']}: FAILED {e}", file=sys.stderr)
    return EXIT_FAILED if failed else EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    from apc.config import get_settings
    from apc.db import connect
    from apc.validate.service import validate

    with connect(get_settings()) as conn:
        r = validate(conn, tickers=args.ticker)
    print(
        f"{r.candidates} candidates: validated {r.validated}, needs review {r.needs_review}, "
        f"quarantined {r.quarantined}; failures by check {r.failures_by_check or '-'}"
    )
    return EXIT_OK


def _cmd_index(args: argparse.Namespace) -> int:
    from apc.orchestration import run_index, select_documents

    docs = select_documents(args.ticker, args.fiscal_year, args.document)
    if not docs:
        print("no documents match")
        return EXIT_FAILED
    for doc in docs:
        r = run_index(doc)
        print(f"{doc}: {r['chunks']} chunks from {r['pages']} pages ({r['model']})")
    return EXIT_OK


def _cmd_review(args: argparse.Namespace) -> int:
    import getpass

    from apc.config import get_settings
    from apc.db import connect
    from apc.validate.review import decide, flagged

    with connect(get_settings()) as conn:
        if args.review_command == "list":
            rows = flagged(conn, args.ticker)
            for r in rows:
                value = f" value={r['raw_text']!r}" if args.show_values else ""
                print(
                    f"[{r['candidate_id']}] {r['ticker']} FY{r['fiscal_year']} {r['metric_code']} "
                    f"({r['column_role']}) p{r['page_no']} {r['raw_label']!r}{value} "
                    f"method={r['extraction_method']} why={r['failed_checks'] or r['notes']}"
                )
            print(f"{len(rows)} flagged")
            return EXIT_OK
        decide(
            conn,
            args.candidate_id,
            args.review_command,
            reviewer=args.reviewer or getpass.getuser(),
            note=args.note,
        )
        conn.commit()
        print(f"recorded {args.review_command} for {args.candidate_id}; run `apc validate`")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())


def _cmd_eval(args: argparse.Namespace) -> int:
    from apc.api.service import QAService
    from apc.config import get_settings
    from apc.evaluation.runner import HeldoutGuardError, run_eval, summary_lines

    s = get_settings()
    if args.no_llm:
        s = s.model_copy(update={"llm_provider": "disabled"})
    service = QAService.from_settings(s)
    try:
        report = run_eval(
            args.split,
            service=service,
            settings=s,
            final=args.final,
            again=args.again,
            save_baseline=args.save_baseline,
        )
    except HeldoutGuardError as e:
        print(e, file=sys.stderr)
        return EXIT_FAILED
    print("\n".join(summary_lines(report)))
    return EXIT_OK


def _cmd_snapshot(args: argparse.Namespace) -> int:
    import json
    import os
    from datetime import UTC, datetime

    from apc.config import REPO_ROOT
    from apc.evaluation.runner import git_state
    from apc.ingest.http import PoliteClient
    from apc.snapshot import build

    s, companies, rows = _load_validated()
    sha, dirty = git_state()
    with PoliteClient(
        s.http_user_agent,
        min_interval=s.http_min_interval_seconds,
        timeout=s.http_timeout_seconds,
        max_attempts=s.http_max_attempts,
        max_bytes=s.http_max_bytes,
        deadline_seconds=s.http_deadline_seconds,
    ) as client:
        snap = build(
            rows,
            companies,
            fetch=lambda url: client.download_pdf(url).content,
            cache_dir=REPO_ROOT / "data" / "cache",
            parsed_dir=REPO_ROOT / "data" / "parsed",
            git_sha=sha + ("-dirty" if dirty else ""),
            generated_at=datetime.now(UTC).replace(microsecond=0).isoformat(),
            workers=args.workers or max(1, (os.cpu_count() or 2) - 1),
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(snap, indent=1, ensure_ascii=False) + "\n")
    counts: dict[str, int] = {}
    for f in snap["facts"]:
        counts[f["status"]] = counts.get(f["status"], 0) + 1
    docs: dict[str, int] = {}
    for d in snap["documents"]:
        docs[d["status"]] = docs.get(d["status"], 0) + 1
    print(f"wrote {args.out}: facts {counts}; reports {docs}")
    return EXIT_OK
