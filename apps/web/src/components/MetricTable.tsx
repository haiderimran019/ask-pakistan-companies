import Link from "next/link";
import { COMPANIES, type MetricCode, YEARS, change, fact, formatChange } from "@/lib/snapshot";
import { FactCell } from "./FactCell";
import { Missing } from "./Missing";
import styles from "./DataTable.module.css";

/** One metric for every company and year, each figure with its source page. */
export function MetricTable({ metric, caption }: { metric: MetricCode; caption: string }) {
  const last = YEARS[YEARS.length - 1];
  const prev = YEARS[YEARS.length - 2];
  return (
    <div className={styles.scroll} role="region" aria-label={caption} tabIndex={0}>
      <table className={styles.table}>
        <caption className={styles.caption}>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Company</th>
            {YEARS.map((y) => (
              <th scope="col" key={y} className={styles.num}>
                FY{y}
              </th>
            ))}
            {prev && (
              <th scope="col" className={styles.num}>
                Change FY{prev}–{last}
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {COMPANIES.map((c) => {
            const pct = prev ? change(fact(c.ticker, prev, metric), fact(c.ticker, last, metric)) : null;
            return (
              <tr key={c.ticker}>
                <th scope="row">
                  <Link href={`/companies/${c.ticker}`}>{c.name}</Link>
                  <span className={styles.ticker}>{c.ticker}</span>
                </th>
                {YEARS.map((y) => (
                  <td key={y} className={styles.num}>
                    <FactCell fact={fact(c.ticker, y, metric)} />
                  </td>
                ))}
                {prev && (
                  <td className={styles.num}>
                    {pct === null ? <Missing reason="needs both years" /> : <span className={styles.value}>{formatChange(pct)}</span>}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
