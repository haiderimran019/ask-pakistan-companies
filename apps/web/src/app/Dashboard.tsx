import { BarChart } from "@/components/BarChart";
import { MetricNav } from "@/components/MetricNav";
import { MetricTable } from "@/components/MetricTable";
import stats from "@/components/Stats.module.css";
import { LATEST_YEAR, type MetricCode, YEARS, counts, metricOf, snapshot } from "@/lib/snapshot";

/** The dashboard for one metric: headline counts, the ranked chart, and the full table. */
export function Dashboard({ metric }: { metric: MetricCode }) {
  const m = metricOf(metric)!;
  const n = counts();
  const built = snapshot.generated_at.slice(0, 10);
  return (
    <>
      <h1>Pakistan&rsquo;s cement companies, from their annual reports</h1>
      <p className={stats.lead}>
        {snapshot.companies.length} PSX-listed cement companies · fiscal years {YEARS[0]} to {LATEST_YEAR} ·
        unconsolidated statements. Every figure is read from the company&rsquo;s own annual report and links to
        the page it is printed on.
      </p>

      <div className={stats.grid}>
        <section aria-labelledby="facts-title" className={stats.card}>
          <h2 id="facts-title">Figures validated</h2>
          <p>
            <span className={stats.big}>{n.validated}</span> of {n.target}
          </p>
          <p className="muted">
            {n.needsReview} pending review · {n.quarantined} failed a check · {n.notFound} not found
          </p>
        </section>
        <section aria-labelledby="reports-title" className={stats.card}>
          <h2 id="reports-title">Annual reports read</h2>
          <p>
            <span className={stats.big}>{n.reportsRead}</span> of {n.reportsExpected}
          </p>
          <p className="muted">Downloaded from PSX or the company&rsquo;s site and checked against a recorded hash.</p>
        </section>
        <section aria-labelledby="built-title" className={stats.card}>
          <h2 id="built-title">Data as of</h2>
          <p>
            <time className={stats.big} dateTime={snapshot.generated_at}>
              {built}
            </time>
          </p>
          <p className="muted">Rules only, no AI-generated numbers.</p>
        </section>
      </div>

      <MetricNav current={metric} />
      <h2>{m.name}</h2>
      <p className="muted">{m.definition}</p>
      <BarChart metric={metric} metricName={m.name} year={LATEST_YEAR} />
      <MetricTable metric={metric} caption={`${m.name} by company and fiscal year`} />
      <p className="muted">
        A value is shown only when it passed every check. &ldquo;p.&nbsp;41&rdquo; opens the original report at that
        page. Amounts are in Pakistani rupees; hover a value for the exact figure.
      </p>
    </>
  );
}
