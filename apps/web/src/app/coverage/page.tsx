import type { Metadata } from "next";
import Link from "next/link";
import { Missing } from "@/components/Missing";
import { StatusLabel, type Tone } from "@/components/StatusLabel";
import table from "@/components/DataTable.module.css";
import stats from "@/components/Stats.module.css";
import { COMPANIES, METRICS, NAMES, STATUS_TEXT, YEARS, counts, fact, snapshot } from "@/lib/snapshot";
import type { Document } from "@/lib/snapshot";

export const metadata: Metadata = { title: "Coverage" };

const TONE: Record<Document["status"], Tone> = {
  processed: "good",
  not_available: "neutral",
  download_failed: "critical",
  hash_mismatch: "critical",
};

const STATEMENT: Record<string, string> = {
  balance_sheet: "financial position",
  profit_or_loss: "profit or loss",
  cash_flow: "cash flows",
};

function pages([a, b]: [number, number]) {
  return a === b ? `p. ${a}` : `pp. ${a}–${b}`;
}

export default function CoveragePage() {
  const n = counts();
  const pct = n.target ? ((n.validated / n.target) * 100).toFixed(0) : "0";
  return (
    <>
      <h1>Coverage</h1>
      <p className={stats.lead}>
        What the snapshot holds: which reports were read, and which figures passed validation. Anything that failed a
        check is shown with its reason, never filled in.
      </p>

      <div className={stats.grid}>
        <section aria-labelledby="validated-title" className={stats.card}>
          <h2 id="validated-title">Figures validated</h2>
          <p>
            <span className={stats.big}>{pct}%</span> <span className="muted">({n.validated} of {n.target})</span>
          </p>
        </section>
        <section aria-labelledby="open-title" className={stats.card}>
          <h2 id="open-title">Not yet shown</h2>
          <dl className={stats.stats}>
            <div>
              <dt>Pending review</dt>
              <dd className={stats.number}>{n.needsReview}</dd>
            </div>
            <div>
              <dt>Failed a check</dt>
              <dd className={stats.number}>{n.quarantined}</dd>
            </div>
            <div>
              <dt>Not found in the report</dt>
              <dd className={stats.number}>{n.notFound}</dd>
            </div>
          </dl>
        </section>
        <section aria-labelledby="pipeline-title" className={stats.card}>
          <h2 id="pipeline-title">How it was built</h2>
          <dl className={stats.stats}>
            <div>
              <dt>Snapshot</dt>
              <dd>
                <time dateTime={snapshot.generated_at}>{snapshot.generated_at.replace("T", " ").replace("+00:00", " UTC")}</time>
              </dd>
            </div>
            <div>
              <dt>Code version</dt>
              <dd>
                <code>{snapshot.git_sha}</code>
              </dd>
            </div>
            <div>
              <dt>Stages</dt>
              <dd>
                <code>
                  {["parser", "detector", "extractor", "validator"].map((k) => snapshot.pipeline[k]).join(" · ")}
                </code>
              </dd>
            </div>
          </dl>
        </section>
      </div>

      <section aria-labelledby="matrix-title" className={stats.section}>
        <h2 id="matrix-title">Validated figures per company</h2>
        <div className={table.scroll} role="region" aria-label="Validated figures per company and year" tabIndex={0}>
          <table className={table.table}>
            <caption className="visually-hidden">Validated figures out of {METRICS.length} per company and year</caption>
            <thead>
              <tr>
                <th scope="col">Company</th>
                {YEARS.map((y) => (
                  <th scope="col" key={y} className={table.num}>
                    FY{y}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {COMPANIES.map((c) => (
                <tr key={c.ticker}>
                  <th scope="row">
                    <Link href={`/companies/${c.ticker}`}>{c.name}</Link>
                  </th>
                  {YEARS.map((y) => {
                    const ok = METRICS.filter((m) => fact(c.ticker, y, m.code)?.value_pkr).length;
                    return (
                      <td key={y} className={`${table.num} ${table.value}`}>
                        {ok} of {METRICS.length}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section aria-labelledby="reports-title" className={stats.section}>
        <h2 id="reports-title">Annual reports</h2>
        <div className={table.scroll} role="region" aria-label="Annual reports" tabIndex={0}>
          <table className={table.table}>
            <caption className="visually-hidden">Each annual report and the statements found in it</caption>
            <thead>
              <tr>
                <th scope="col">Report</th>
                <th scope="col">Status</th>
                <th scope="col">Statements found</th>
              </tr>
            </thead>
            <tbody>
              {snapshot.documents.map((d) => (
                <tr key={d.id}>
                  <th scope="row">
                    <a href={d.url} target="_blank" rel="noopener noreferrer">
                      {NAMES[d.ticker] ?? d.ticker} FY{d.fiscal_year}
                    </a>
                    {d.pages > 0 && <span className={table.ticker}>{d.pages} pages</span>}
                  </th>
                  <td>
                    <StatusLabel tone={TONE[d.status]}>{STATUS_TEXT[d.status]}</StatusLabel>
                    {d.status !== "processed" && d.note && <span className={table.note}>{d.note}</span>}
                  </td>
                  <td>
                    {Object.keys(d.statements).length === 0 ? (
                      <Missing reason={d.status === "processed" ? "none found" : "not read"} />
                    ) : (
                      Object.entries(d.statements)
                        .map(([k, v]) => `${STATEMENT[k] ?? k} (${pages(v)})`)
                        .join(" · ")
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
