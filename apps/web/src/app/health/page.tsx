import type { Metadata } from "next";
import { type EvaluationSummary, type Health, type Rate, apiBase } from "@/lib/api";
import { Missing } from "@/components/DataTable";
import table from "@/components/DataTable.module.css";
import styles from "./health.module.css";

export const metadata: Metadata = { title: "Health" };
export const dynamic = "force-dynamic";

async function load(): Promise<Health> {
  const res = await fetch(`${apiBase()}/api/health`, { cache: "no-store" });
  if (!res.ok) throw new Error(`health endpoint returned ${res.status}`);
  return (await res.json()) as Health;
}

function pct(r: Rate | undefined): string {
  if (!r || r.value === null || r.value === undefined) return "";
  return `${(r.value * 100).toFixed(1)}%`;
}

function goldComplete(s: EvaluationSummary): boolean {
  return s.gold_target !== null && s.gold_target > 0 && s.gold_labelled === s.gold_target && !s.pending_gold;
}

function RateValue({ rate, needsGold }: { rate: Rate | undefined; needsGold?: boolean }) {
  if (!rate || rate.value == null || rate.hits == null || rate.total == null) {
    return <Missing reason={needsGold ? "pending gold labels" : "not measured yet"} />;
  }
  return (
    <>
      <span className={styles.number}>{pct(rate)}</span>{" "}
      <span className="muted">
        ({rate.hits} of {rate.total})
      </span>
    </>
  );
}

const ROWS: { key: keyof EvaluationSummary; label: string; needsGold?: boolean }[] = [
  { key: "coverage", label: "Coverage (target facts with a validated value)" },
  { key: "extraction_accuracy", label: "Extraction accuracy", needsGold: true },
  { key: "citation_correctness", label: "Citation correctness", needsGold: true },
  { key: "route_accuracy", label: "Question routing accuracy" },
  { key: "plan_accuracy", label: "Query plan accuracy" },
  { key: "answer_accuracy", label: "Answer accuracy", needsGold: true },
  { key: "refusal_accuracy", label: "Refusal accuracy (unanswerable questions refused)" },
  { key: "false_refusal_rate", label: "False refusal rate (answerable questions refused)" },
];

function Evaluation({ dev, heldout }: Health["evaluation"]) {
  if (!dev && !heldout) {
    return <p>No evaluation has been recorded yet.</p>;
  }
  return (
    <div className={table.scroll} role="region" aria-label="Evaluation results" tabIndex={0}>
      <table className={table.table}>
        <caption className="visually-hidden">Evaluation results by split</caption>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className={table.num}>
              Development split
            </th>
            <th scope="col" className={table.num}>
              Held-out split
            </th>
          </tr>
        </thead>
        <tbody>
          {ROWS.map((r) => (
            <tr key={r.key}>
              <th scope="row">{r.label}</th>
              {[dev, heldout].map((s, i) => (
                <td key={i} className={table.num}>
                  {s ? (
                    <RateValue
                      rate={r.needsGold && !goldComplete(s) ? undefined : (s[r.key] as Rate)}
                      needsGold={r.needsGold}
                    />
                  ) : (
                    <Missing reason="not run yet" />
                  )}
                </td>
              ))}
            </tr>
          ))}
          <tr>
            <th scope="row">Gold labels filled in</th>
            {[dev, heldout].map((s, i) => (
              <td key={i} className={table.num}>
                {s ? `${s.gold_labelled ?? 0} of ${s.gold_target ?? 0} facts` : <Missing reason="not run yet" />}
              </td>
            ))}
          </tr>
          <tr>
            <th scope="row">Run</th>
            {[dev, heldout].map((s, i) => (
              <td key={i} className="muted">
                {!s ? (
                  <Missing reason="not run yet" />
                ) : s.run_at || s.git_sha ? (
                  [s.run_at, s.git_sha].filter(Boolean).join(" · ")
                ) : (
                  <Missing reason="not recorded" />
                )}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}

export default async function HealthPage() {
  const h = await load();
  const q = h.queries_7d;
  return (
    <>
      <h1>System health</h1>
      <p className="muted">Live from the database when this page was loaded.</p>

      <div className={styles.grid}>
        <section aria-labelledby="docs-title" className={styles.card}>
          <h2 id="docs-title">Documents and facts</h2>
          <dl className={styles.stats}>
            <div>
              <dt>Annual reports ingested</dt>
              <dd>
                <span className={styles.number}>{h.documents.current}</span> of {h.documents.expected}
              </dd>
            </div>
            <div>
              <dt>Companies with a report</dt>
              <dd>
                <span className={styles.number}>{h.documents.companies}</span> of 10
              </dd>
            </div>
            <div>
              <dt>Headline facts answerable</dt>
              <dd>
                <span className={styles.number}>{h.facts.answerable}</span> of {h.facts.target}
              </dd>
            </div>
          </dl>
        </section>

        <section aria-labelledby="queries-title" className={styles.card}>
          <h2 id="queries-title">Questions, last 7 days</h2>
          {q.count === 0 ? (
            <p>No questions have been asked in the last 7 days.</p>
          ) : (
            <dl className={styles.stats}>
              <div>
                <dt>Questions</dt>
                <dd className={styles.number}>{q.count}</dd>
              </div>
              <div>
                <dt>Latency p50 / p95</dt>
                <dd>
                  {q.p50_ms == null || q.p95_ms == null ? (
                    <Missing reason="not measured" />
                  ) : (
                    <>
                      <span className={styles.number}>{q.p50_ms}</span> /{" "}
                      <span className={styles.number}>{q.p95_ms}</span> ms
                    </>
                  )}
                </dd>
              </div>
              <div>
                <dt>LLM cost</dt>
                <dd>
                  <span className={styles.number}>${Number(q.cost_usd).toFixed(4)}</span>
                </dd>
              </div>
              <div>
                <dt>Refused / errors</dt>
                <dd>
                  <span className={styles.number}>{q.refused}</span> / <span className={styles.number}>{q.errors}</span>
                </dd>
              </div>
            </dl>
          )}
        </section>
      </div>

      <section aria-labelledby="failures-title" className={styles.section}>
        <h2 id="failures-title">Open pipeline failures</h2>
        <p className="muted">
          Anything that failed a check is quarantined with a reason, never dropped silently.
        </p>
        {h.open_failures.length === 0 ? (
          <p>No open failures.</p>
        ) : (
          <div className={table.scroll} role="region" aria-label="Open pipeline failures" tabIndex={0}>
            <table className={table.table}>
              <caption className="visually-hidden">Open failures by stage and reason</caption>
              <thead>
                <tr>
                  <th scope="col">Stage</th>
                  <th scope="col">Reason</th>
                  <th scope="col" className={table.num}>
                    Open
                  </th>
                </tr>
              </thead>
              <tbody>
                {h.open_failures.map((f) => (
                  <tr key={`${f.stage}-${f.reason_code}`}>
                    <td>{f.stage}</td>
                    <td>
                      <code>{f.reason_code}</code>
                    </td>
                    <td className={`${table.num} ${styles.number}`}>{f.open}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-labelledby="eval-title" className={styles.section}>
        <h2 id="eval-title">Evaluation</h2>
        <p className="muted">
          Measured on 50 test questions and 150 hand-labelled facts, tuned on the development
          split and reported once on the held-out split. Rates that need the hand-labelled
          values stay pending until those labels are filled in.
        </p>
        <Evaluation {...h.evaluation} />
      </section>
    </>
  );
}
