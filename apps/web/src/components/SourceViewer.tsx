"use client";

import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import type { Citation } from "@/lib/api";
import { pdfUrl } from "@/lib/api";
import { describe } from "@/lib/citations";
import styles from "./SourceViewer.module.css";

// react-pdf reads browser globals on import, so it is never server-rendered.
const PdfPage = dynamic(() => import("./PdfPage"), {
  ssr: false,
  loading: () => <p className="muted">Loading the viewer…</p>,
});

interface Props {
  citation: Citation;
  names: Record<string, string>;
  /** true at wide widths: shown beside the answer; otherwise a modal dialog. */
  inline: boolean;
  onClose: () => void;
}

function Contents({ citation, names, onClose }: Omit<Props, "inline">) {
  const [failed, setFailed] = useState(false);
  const title = describe(citation, names);
  return (
    <>
      <div className={styles.head}>
        <h2 id="viewer-title" className={styles.title}>
          {title}
        </h2>
        <button type="button" className={`button-secondary ${styles.close}`} onClick={onClose}>
          Close<span className="visually-hidden"> source</span>
        </button>
      </div>
      {citation.raw_text && (
        <p className={styles.printed}>
          {citation.label ? `${citation.label}: ` : ""}printed as{" "}
          <strong className={styles.figure}>{citation.raw_text}</strong>
          {citation.bbox ? " (highlighted below)" : ""}
        </p>
      )}
      {citation.excerpt && <blockquote className={styles.excerpt}>{citation.excerpt}</blockquote>}
      {failed || !citation.document_id || !citation.page_no ? (
        <p role="alert" className={styles.failed}>
          The page couldn&rsquo;t be shown here.
          {!citation.source_url && " The original report's link isn't available either."}
          {citation.source_url && (
            <>
              {" "}
              <a href={citation.source_url} target="_blank" rel="noopener noreferrer">
                Open the original report
              </a>
              {citation.page_no ? ` and go to page ${citation.page_no}.` : "."}
            </>
          )}
        </p>
      ) : (
        <PdfPage
          key={`${citation.document_id}-${citation.page_no}`}
          file={pdfUrl(citation.document_id)}
          pageNumber={citation.page_no}
          bbox={citation.bbox}
          onError={() => setFailed(true)}
        />
      )}
      {citation.source_url && !failed && (
        <p className="muted">
          <a href={citation.source_url} target="_blank" rel="noopener noreferrer">
            Original report on the publisher&rsquo;s site
          </a>
        </p>
      )}
    </>
  );
}

/** Shows the cited page with the figure highlighted. */
export function SourceViewer({ citation, names, inline, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const d = dialog.current;
    if (!inline && d && !d.open) d.showModal();
    // Close the modal before it unmounts, so the page stops being inert and focus can return.
    return () => {
      if (d?.open) d.close();
    };
  }, [inline, citation.id]);

  // The side panel is not modal, so focus may be anywhere on the page: Escape closes it from there too.
  useEffect(() => {
    if (!inline) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [inline, onClose]);

  if (inline) {
    return (
      <aside className={styles.aside} aria-labelledby="viewer-title">
        <Contents key={citation.id} citation={citation} names={names} onClose={onClose} />
      </aside>
    );
  }
  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-labelledby="viewer-title"
      onClose={onClose}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <Contents key={citation.id} citation={citation} names={names} onClose={onClose} />
    </dialog>
  );
}
