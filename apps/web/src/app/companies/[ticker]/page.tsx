import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { FactCell } from "@/components/FactCell";
import { SourceLink } from "@/components/SourceLink";
import { StatusLabel } from "@/components/StatusLabel";
import table from "@/components/DataTable.module.css";
import stats from "@/components/Stats.module.css";
import { COMPANIES, METRICS, STATUS_TEXT, YEARS, fact, snapshot } from "@/lib/snapshot";

export const dynamicParams = false;

export function generateStaticParams() {
  return COMPANIES.map((c) => ({ ticker: c.ticker }));
}

export async function generateMetadata({ params }: { params: Promise<{ ticker: string }> }): Promise<Metadata> {
  const { ticker } = await params;
  return { title: COMPANIES.find((c) => c.ticker === ticker)?.name ?? "Company" };
}

export default async function CompanyPage({ params }: { params: Promise<{ ticker: string }> }) {
  const { ticker } = await params;
  const company = COMPANIES.find((c) => c.ticker === ticker);
  if (!company) notFound();
  const docs = snapshot.documents.filter((d) => d.ticker === ticker);
  const cited = METRICS.flatMap((m) =>
    YEARS.map((y) => ({ m, y, f: fact(ticker, y, m.code) })).filter((x) => x.f && x.f.citations.length > 0),
  );

  return (
    <>
      <p className="muted">
        <Link href="/">Dashboard</Link> / {company.ticker}
      </p>
      <h1>{company.name}</h1>
      <p className={stats.lead}>
        Headline figures from the unconsolidated statements of each year&rsquo;s annual report.{" "}
        <a href={company.psx_url} target="_blank" rel="noopener noreferrer">
          PSX company page
        </a>
      </p>

      <div className={table.scroll} role="region" aria-label={`${company.name} figures`} tabIndex={0}>
        <table className={table.table}>
          <caption className={table.caption}>Figures by fiscal year</caption>
          <thead>
            <tr>
              <th scope="col">Metric</th>
              {YEARS.map((y) => (
                <th scope="col" key={y} className={table.num}>
                  FY{y}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {METRICS.map((m) => (
              <tr key={m.code}>
                <th scope="row">
                  <Link href={m.code === "revenue" ? "/" : `/metrics/${m.code}`}>{m.name}</Link>
                </th>
                {YEARS.map((y) => (
                  <td key={y} className={table.num}>
                    <FactCell fact={fact(ticker, y, m.code)} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <section aria-labelledby="lines-title" className={stats.section}>
        <h2 id="lines-title">Where each figure is printed</h2>
        <p className="muted">
          The exact line read from each report. Total debt is the sum of its four printed components.
        </p>
        {cited.length === 0 ? (
          <p>No figure has been read from this company&rsquo;s reports yet.</p>
        ) : (
          cited.map(({ m, y, f }) => (
            <div key={`${m.code}-${y}`} className={stats.group}>
              <h3>
                {m.name}, FY{y}
              </h3>
              <ul className={stats.sources}>
                {f!.citations.map((c) => (
                  <li key={`${c.doc}-${c.page}-${c.component}-${c.printed}`}>
                    <SourceLink citation={c} variant="full" />
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}
      </section>

      <section aria-labelledby="reports-title" className={stats.section}>
        <h2 id="reports-title">Annual reports</h2>
        <ul className={stats.sources}>
          {docs.map((d) => (
            <li key={d.id} className={stats.report}>
              <StatusLabel tone={d.status === "processed" ? "good" : "neutral"}>{STATUS_TEXT[d.status]}</StatusLabel>{" "}
              <a href={d.url} target="_blank" rel="noopener noreferrer">
                {d.label || `FY${d.fiscal_year} annual report`}
              </a>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
