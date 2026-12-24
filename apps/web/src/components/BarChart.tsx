import { COMPANIES, type MetricCode, exactPkr, fact, formatPkr, missingReason } from "@/lib/snapshot";
import styles from "./BarChart.module.css";

interface Props {
  metric: MetricCode;
  metricName: string;
  year: number;
}

/**
 * Companies ranked by one metric in one year. One series, so one colour and no legend; the
 * top bar carries the only direct label, every bar shows its value on hover or focus, and the
 * table below is the full table view. Only validated figures are plotted.
 */
export function BarChart({ metric, metricName, year }: Props) {
  const rows = COMPANIES.map((c) => ({ c, f: fact(c.ticker, year, metric) }));
  const plotted = rows
    .filter((r) => r.f?.value_pkr)
    .map((r) => ({ ...r, v: Number(r.f!.value_pkr) }))
    .sort((a, b) => b.v - a.v);
  const left = rows.filter((r) => !r.f?.value_pkr);
  const title = `${metricName}, FY${year}, ranked`;

  if (plotted.length === 0) {
    return (
      <figure className={styles.figure}>
        <figcaption className={styles.title}>{title}</figcaption>
        <p>No company has a validated figure for this year yet.</p>
      </figure>
    );
  }

  const lo = Math.min(0, ...plotted.map((p) => p.v));
  const hi = Math.max(0, ...plotted.map((p) => p.v));
  const span = hi - lo || 1;
  const zero = ((0 - lo) / span) * 100;

  return (
    <figure className={styles.figure}>
      <figcaption className={styles.title}>{title}</figcaption>
      <ol className={styles.bars} aria-label={title}>
        {plotted.map(({ c, f, v }, i) => {
          const start = ((Math.min(0, v) - lo) / span) * 100;
          const width = (Math.abs(v) / span) * 100;
          const label = `${c.name}: ${formatPkr(f!.value_pkr!)}`;
          return (
            <li key={c.ticker} className={styles.row}>
              <span className={styles.name}>{c.name}</span>
              <span className={styles.track} role="img" tabIndex={0} aria-label={`${label} (${exactPkr(f!.value_pkr!)})`}>
                <span className={styles.zero} style={{ left: `${zero}%` }} aria-hidden="true" />
                <span
                  className={v < 0 ? `${styles.bar} ${styles.negative}` : styles.bar}
                  style={{ left: `${start}%`, width: `${Math.max(width, 0.5)}%` }}
                  aria-hidden="true"
                />
                {i === 0 && (
                  <span className={styles.direct} aria-hidden="true">
                    {formatPkr(f!.value_pkr!)}
                  </span>
                )}
                <span className={styles.tooltip} aria-hidden="true">
                  <strong>{c.name}</strong>
                  <span>{formatPkr(f!.value_pkr!)}</span>
                  <span className={styles.exact}>{exactPkr(f!.value_pkr!)}</span>
                </span>
              </span>
            </li>
          );
        })}
      </ol>
      {left.length > 0 && (
        <p className="muted">
          Not plotted:{" "}
          {left.map(({ c, f }, i) => (
            <span key={c.ticker}>
              {i > 0 && "; "}
              {c.name} ({missingReason(f)})
            </span>
          ))}
          .
        </p>
      )}
    </figure>
  );
}
