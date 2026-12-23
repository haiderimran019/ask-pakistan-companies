import type { Citation } from "./api";

/** Split text into plain runs and citation markers such as "[c1]" or "[n2]". */
export type Run = { kind: "text"; text: string } | { kind: "cite"; id: string };

const MARKER = /\s?\[([cn]\d+)\]/g;

export function splitCitations(text: string): Run[] {
  const runs: Run[] = [];
  let last = 0;
  for (const m of text.matchAll(MARKER)) {
    const at = m.index ?? 0;
    if (at > last) runs.push({ kind: "text", text: text.slice(last, at) });
    runs.push({ kind: "cite", id: m[1] });
    last = at + m[0].length;
  }
  if (last < text.length) runs.push({ kind: "text", text: text.slice(last) });
  return runs;
}

/** "Kohat Cement FY2026 report, page 41" — the words a citation is announced with. */
export function describe(c: Citation, names: Record<string, string>): string {
  const company = c.ticker ? (names[c.ticker] ?? c.ticker) : "";
  const year = c.fiscal_year ? `FY${c.fiscal_year}` : "";
  const subject = [company, year].filter(Boolean).join(" ");
  const page = c.page_no ? `, page ${c.page_no}` : "";
  const kind = c.kind === "restated" ? " (restated in the next year's report)" : "";
  return `${subject ? `${subject} report` : "Annual report"}${page}${kind}`;
}
