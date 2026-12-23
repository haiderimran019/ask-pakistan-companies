"use client";

import type { Citation, Table } from "@/lib/api";
import { CitationButton } from "./CitationButton";
import styles from "./DataTable.module.css";

interface Props {
  table: Table;
  caption: string;
  citations: Record<string, Citation>;
  names: Record<string, string>;
  activeId: string | null;
  onOpen: (citation: Citation, opener: HTMLButtonElement) => void;
}

/** A missing value: a dash for sighted readers, always followed by its reason. */
export function Missing({ reason }: { reason: string }) {
  return (
    <span className={styles.missing}>
      <span aria-hidden="true">— </span>
      {reason}
    </span>
  );
}

/** The comparison table: one row per company, every figure with its citation. */
export function DataTable({ table, caption, citations, names, activeId, onOpen }: Props) {
  return (
    <div className={styles.scroll} role="region" aria-label={caption} tabIndex={0}>
      <table className={styles.table}>
        <caption className={styles.caption}>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Company</th>
            {table.columns.map((c) => (
              <th scope="col" key={c.key} className={styles.num}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row) => (
            <tr key={row.ticker}>
              <th scope="row">
                {row.company}
                <span className={styles.ticker}>{row.ticker}</span>
              </th>
              {table.columns.map((c) => {
                const cell = row.cells[c.key];
                if (!cell)
                  return (
                    <td key={c.key} className={styles.num}>
                      <Missing reason="not available" />
                    </td>
                  );
                const missing = cell.status === "not_extracted" || cell.status === "not_validated";
                return (
                  <td key={c.key} className={styles.num}>
                    {missing ? (
                      <Missing reason={cell.display} />
                    ) : (
                      <span className={styles.value}>{cell.display}</span>
                    )}
                    {cell.citation_ids.length > 0 && (
                      <span className={styles.cites}>
                        {cell.citation_ids.map((id) => (
                          <CitationButton
                            key={id}
                            id={id}
                            citation={citations[id]}
                            names={names}
                            active={activeId === id}
                            onOpen={onOpen}
                          />
                        ))}
                      </span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
