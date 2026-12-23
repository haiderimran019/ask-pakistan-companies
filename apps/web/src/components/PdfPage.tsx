"use client";

import { useEffect, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import styles from "./SourceViewer.module.css";

// Must be set in the module that renders react-pdf components (react-pdf docs).
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

interface Props {
  file: string;
  pageNumber: number;
  /** x0, top, x1, bottom in PDF points from the page's top-left corner (pdfplumber). */
  bbox: [number, number, number, number] | null;
  onError: () => void;
}

export default function PdfPage({ file, pageNumber, bbox, onError }: Props) {
  const holder = useRef<HTMLDivElement>(null);
  const mark = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [pageWidthPt, setPageWidthPt] = useState<number | null>(null);

  useEffect(() => {
    const el = holder.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const scale = pageWidthPt && width ? width / pageWidthPt : null;

  useEffect(() => {
    if (scale && mark.current) mark.current.scrollIntoView({ block: "center" });
  }, [scale, bbox, pageNumber]);

  return (
    <div ref={holder} className={styles.page}>
      {width > 0 && (
        <Document
          file={file}
          onLoadError={onError}
          loading={<p className="muted">Loading the report…</p>}
          error={<span />}
        >
          <Page
            pageNumber={pageNumber}
            width={width}
            renderTextLayer={false}
            renderAnnotationLayer={false}
            onLoadSuccess={(p) => setPageWidthPt(p.originalWidth)}
            onRenderError={onError}
            onLoadError={onError}
            error={<span />}
            loading={<p className="muted">Loading page {pageNumber}…</p>}
          />
        </Document>
      )}
      {scale && bbox && (
        <div
          ref={mark}
          className={styles.highlight}
          aria-hidden="true"
          style={{
            left: bbox[0] * scale,
            top: bbox[1] * scale,
            width: (bbox[2] - bbox[0]) * scale,
            height: (bbox[3] - bbox[1]) * scale,
          }}
        />
      )}
    </div>
  );
}
