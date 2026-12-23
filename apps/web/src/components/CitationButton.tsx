"use client";

import { useId } from "react";
import type { Citation } from "@/lib/api";
import { describe } from "@/lib/citations";
import styles from "./CitationButton.module.css";

interface Props {
  citation: Citation | undefined;
  id: string;
  names: Record<string, string>;
  /** This citation is the one shown in the source viewer. */
  active: boolean;
  onOpen: (citation: Citation, opener: HTMLButtonElement) => void;
  /** "marker" inside text and table cells; "full" for the sources list. */
  variant?: "marker" | "full";
}

/** A citation. Opens the source viewer at the cited page and figure. */
export function CitationButton({ citation, id, names, active, onOpen, variant = "marker" }: Props) {
  const printedId = useId();
  const full = variant === "full";
  const where = citation ? describe(citation, names) : "";
  const name = citation ? `Source ${id}: ${where}` : `Source ${id}`;
  const cls = full ? `${styles.cite} ${styles.full}` : styles.cite;
  const label = full ? (
    <>
      <span className={styles.id}>{id}</span>
      <span>{where}</span>
    </>
  ) : (
    id
  );

  if (!citation) return <span className={styles.unlinked}>[{id}]</span>;

  // No stored copy of the page: link to the original report instead of the viewer.
  if (!citation.document_id) {
    if (!citation.source_url) {
      return full ? (
        <span className={cls}>
          {label} <span>(page not available)</span>
        </span>
      ) : (
        <span className={styles.unlinked}>[{id}]</span>
      );
    }
    return (
      <a className={cls} href={citation.source_url} target="_blank" rel="noopener noreferrer" aria-label={`${name}, original report`}>
        {label}
      </a>
    );
  }

  const printed = full && citation.raw_text ? citation.raw_text : null;
  return (
    <button
      type="button"
      className={cls}
      aria-label={name}
      aria-describedby={printed ? printedId : undefined}
      aria-current={active ? "true" : undefined}
      onClick={(e) => onOpen(citation, e.currentTarget)}
    >
      {label}
      {printed && <span id={printedId}> — printed as {printed}</span>}
    </button>
  );
}
