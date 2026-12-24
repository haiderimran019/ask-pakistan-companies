import { type Citation, NAMES, document, sourceHref } from "@/lib/snapshot";
import styles from "./SourceLink.module.css";

interface Props {
  citation: Citation;
  /** "marker" in table cells; "full" in a list of sources, with the printed line. */
  variant?: "marker" | "full";
}

/** "Kohat Cement Company Limited FY2026 report, page 41" — the words a source is announced with. */
function describeSource(c: Citation): string {
  const d = document(c.doc);
  const company = d ? (NAMES[d.ticker] ?? d.ticker) : c.doc;
  const year = d ? ` FY${d.fiscal_year}` : "";
  return `${company}${year} report, page ${c.page}`;
}

/** A citation: opens the company's own annual report at the page the figure is printed on. */
export function SourceLink({ citation, variant = "marker" }: Props) {
  const href = sourceHref(citation);
  const where = describeSource(citation);
  const full = variant === "full";
  const cls = full ? `${styles.cite} ${styles.full}` : styles.cite;
  if (!href) return <span className={styles.unlinked}>p. {citation.page}</span>;
  return (
    <a className={cls} href={href} target="_blank" rel="noopener noreferrer">
      {full ? (
        <>
          <span className={styles.id}>p. {citation.page}</span>
          <span>
            {citation.label || "Unlabelled line"} — printed as <span className={styles.printed}>{citation.printed}</span>
          </span>
          <span className="visually-hidden">, {where}, opens the original PDF</span>
        </>
      ) : (
        <>
          p. {citation.page}
          {/* The visible text starts the accessible name; the rest says what and where. */}
          <span className="visually-hidden">
            , {where}: {citation.label || "unlabelled line"}, printed as {citation.printed}, opens the original PDF
          </span>
        </>
      )}
    </a>
  );
}
