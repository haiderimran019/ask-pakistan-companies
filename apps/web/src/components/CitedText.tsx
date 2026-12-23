"use client";

import type { Citation } from "@/lib/api";
import { splitCitations } from "@/lib/citations";
import { CitationButton } from "./CitationButton";

interface Props {
  text: string;
  citations: Record<string, Citation>;
  names: Record<string, string>;
  activeId: string | null;
  onOpen: (citation: Citation, opener: HTMLButtonElement) => void;
}

/** Text whose [c1] / [n1] markers become citation buttons. */
export function CitedText({ text, citations, names, activeId, onOpen }: Props) {
  return (
    <>
      {splitCitations(text).map((run, i) =>
        run.kind === "text" ? (
          <span key={i}>{run.text}</span>
        ) : (
          <span key={i}>
            {" "}
            <CitationButton
              id={run.id}
              citation={citations[run.id]}
              names={names}
              active={activeId === run.id}
              onOpen={onOpen}
            />
          </span>
        ),
      )}
    </>
  );
}
