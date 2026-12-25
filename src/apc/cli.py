"""Command-line entry point: `apc <command>`.

The dashboard's data is built in two steps: `apc fetch` admits new reports to the manifest
(download, identity check, SHA-256), then `apc snapshot` reads every admitted report and
writes apps/web/src/data/snapshot.json.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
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

    sub.add_parser("manifest-validate", help="validate data/companies.csv and data/manifest.csv")

    fe = sub.add_parser("fetch", help="download pending reports and record their SHA-256")
    fe.add_argument("--ticker", action="append", help="limit to ticker (repeatable)")
    fe.add_argument("--fiscal-year", type=int, action="append", help="limit to year (repeatable)")

    f = sub.add_parser("add-file", help="record a PDF a human supplied (blocked download)")
    f.add_argument("--ticker", required=True)
    f.add_argument("--fiscal-year", type=int, required=True)
    f.add_argument("--path", type=Path, required=True)
    f.add_argument(
        "--skip-identity-check",
        action="store_true",
        help="record even if the cover pages cannot confirm company and year (scanned PDFs)",
    )

    sn = sub.add_parser("snapshot", help="build the dashboard's JSON snapshot from the PDFs")
    sn.add_argument("--out", type=Path, default=Path("apps/web/src/data/snapshot.json"))
    sn.add_argument(
        "--workers", type=int, default=0, help="parse processes (default: CPU count minus one)"
    )
    return parser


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
        "manifest-validate": _cmd_manifest_validate,
        "fetch": _cmd_fetch,
        "add-file": _cmd_add_file,
        "snapshot": _cmd_snapshot,
    }[args.command]
    return handler(args)


def _load_validated():
    from apc.config import get_settings
    from apc.manifest import load_companies, load_manifest, validate_manifest

    s = get_settings()
    companies = load_companies(s.companies_path)
    rows = load_manifest(s.manifest_path)
    validate_manifest(rows, companies)
    return s, companies, rows


def _client(s):
    from apc.ingest.http import PoliteClient

    return PoliteClient(
        s.http_user_agent,
        min_interval=s.http_min_interval_seconds,
        timeout=s.http_timeout_seconds,
        max_attempts=s.http_max_attempts,
        max_bytes=s.http_max_bytes,
        deadline_seconds=s.http_deadline_seconds,
    )


def _git_state() -> tuple[str, bool]:
    """Short HEAD sha, and whether src/ has uncommitted changes (stamped on the snapshot)."""
    from apc.config import REPO_ROOT

    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed arguments, no user input
            ["git", *args],  # noqa: S607 - git from PATH, as in every developer workflow
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()

    try:
        return git("rev-parse", "--short", "HEAD"), bool(git("status", "--porcelain", "src"))
    except (OSError, subprocess.SubprocessError):
        return "unknown", True


def _known_hashes(rows) -> dict[str, tuple[str, int, str]]:
    return {r.sha256: r.key for r in rows if r.sha256}


def _cmd_manifest_validate(args: argparse.Namespace) -> int:
    from apc.manifest import ManifestError

    try:
        _, companies, rows = _load_validated()
    except ManifestError as e:
        print(e, file=sys.stderr)
        return EXIT_FAILED
    print(f"ok: {len(companies)} companies, {len(rows)} manifest rows")
    return EXIT_OK


def _cmd_fetch(args: argparse.Namespace) -> int:
    from apc.config import CACHE_DIR
    from apc.ingest.service import Outcome, fetch_row
    from apc.manifest import ManifestStatus, write_manifest

    s, companies, rows = _load_validated()
    selected = [
        r
        for r in rows
        if r.status == ManifestStatus.PENDING
        and (not args.ticker or r.ticker in args.ticker)
        and (not args.fiscal_year or r.fiscal_year in args.fiscal_year)
    ]
    by_key = {r.key: r for r in rows}
    counts: dict[str, int] = {}
    blocked = []
    with _client(s) as client:
        for row in selected:
            result = fetch_row(
                row,
                companies[row.ticker],
                client,
                known=_known_hashes(by_key.values()),
                cache_dir=CACHE_DIR,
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
    print("summary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing to do")
    if blocked:
        print("\nBLOCKED: please download these files manually and run `apc add-file`:")
        for r in blocked:
            print(f"  {r.ticker} FY{r.fiscal_year}: {r.source_url}")
        return EXIT_BLOCKED
    return EXIT_FAILED if counts.get(Outcome.FAILED.value) else EXIT_OK


def _cmd_add_file(args: argparse.Namespace) -> int:
    from apc.config import CACHE_DIR
    from apc.ingest.service import Outcome, add_file
    from apc.manifest import write_manifest

    s, companies, rows = _load_validated()
    by_key = {r.key: r for r in rows}
    matches = [r for r in rows if r.ticker == args.ticker and r.fiscal_year == args.fiscal_year]
    if not matches:
        print(
            "no manifest row for that ticker/year; add it to data/manifest.csv first",
            file=sys.stderr,
        )
        return EXIT_FAILED
    result = add_file(
        matches[0],
        companies[args.ticker],
        args.path,
        known=_known_hashes(rows),
        cache_dir=CACHE_DIR,
        skip_identity=args.skip_identity_check,
    )
    print(
        f"{args.ticker} FY{args.fiscal_year}: {result.outcome.value}"
        + (f" ({result.reason})" if result.reason else "")
    )
    if result.outcome != Outcome.ADDED:
        return EXIT_FAILED
    by_key[result.row.key] = result.row
    write_manifest(s.manifest_path, by_key.values())
    return EXIT_OK


def _cmd_snapshot(args: argparse.Namespace) -> int:
    import json
    import os
    from datetime import UTC, datetime

    from apc.config import CACHE_DIR, PARSED_DIR
    from apc.snapshot import build

    s, companies, rows = _load_validated()
    sha, dirty = _git_state()
    with _client(s) as client:
        snap = build(
            rows,
            companies,
            fetch=lambda url: client.download_pdf(url).content,
            cache_dir=CACHE_DIR,
            parsed_dir=PARSED_DIR,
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
