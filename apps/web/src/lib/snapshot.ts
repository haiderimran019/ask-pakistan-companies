/**
 * The data behind every page: a snapshot built by `apc snapshot` from the companies' own
 * annual reports and bundled at build time. There is no server or database at run time.
 */
import data from "@/data/snapshot.json";

type FactStatus = "validated" | "needs_review" | "quarantined" | "not_found";
export type MetricCode = "revenue" | "profit_after_tax" | "total_debt" | "total_assets" | "cash";

export interface Citation {
  doc: string;
  page: number;
  bbox: number[] | null;
  label: string;
  printed: string;
  unit_scale: number;
  component: string;
  status: string;
}

export interface Fact {
  ticker: string;
  fiscal_year: number;
  metric: MetricCode;
  status: FactStatus;
  value_pkr: string | null;
  citations: Citation[];
  reason?: string;
  restatement_pending?: boolean;
  restated?: { value_pkr: string; labelled: boolean; citations: Citation[] } | null;
}

export interface Document {
  id: string;
  ticker: string;
  fiscal_year: number;
  period_end: string;
  label: string;
  url: string;
  status: "processed" | "not_available" | "download_failed" | "hash_mismatch";
  note: string;
  pages: number;
  statements: Record<string, [number, number]>;
}

export interface Snapshot {
  version: number;
  generated_at: string;
  git_sha: string;
  pipeline: Record<string, string | boolean>;
  basis: string;
  metrics: { code: MetricCode; name: string; definition: string }[];
  debt_components: Record<string, string>;
  companies: { ticker: string; name: string; psx_url: string }[];
  documents: Document[];
  facts: Fact[];
}

export const snapshot = data as unknown as Snapshot;

export const YEARS = [...new Set(snapshot.documents.map((d) => d.fiscal_year))].sort();
export const LATEST_YEAR = YEARS[YEARS.length - 1];
export const METRICS = snapshot.metrics;
export const COMPANIES = snapshot.companies;
export const NAMES: Record<string, string> = Object.fromEntries(COMPANIES.map((c) => [c.ticker, c.name]));
const DOCS = new Map(snapshot.documents.map((d) => [d.id, d]));
const FACTS = new Map(snapshot.facts.map((f) => [`${f.ticker}|${f.fiscal_year}|${f.metric}`, f]));

export function metricOf(code: string) {
  return METRICS.find((m) => m.code === code);
}

export function fact(ticker: string, year: number, metric: MetricCode): Fact | undefined {
  return FACTS.get(`${ticker}|${year}|${metric}`);
}

export function document(id: string): Document | undefined {
  return DOCS.get(id);
}

/** The official report, opened at the cited page. */
export function sourceHref(c: Citation): string | null {
  const d = DOCS.get(c.doc);
  return d ? `${d.url}#page=${c.page}` : null;
}

/** "Rs 123.4 bn"; a loss is "−Rs 1.2 bn". Exact rupees stay in the title and the table view. */
export function formatPkr(value: string | number): string {
  const n = Number(value);
  const abs = Math.abs(n) / 1e9;
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  const text = `Rs ${abs.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })} bn`;
  return n < 0 ? `−${text}` : text;
}

/** Exact rupees, for accessible names and tooltips: "Rs 123,456,789,000". */
export function exactPkr(value: string): string {
  const neg = value.startsWith("-");
  const digits = neg ? value.slice(1) : value;
  return `${neg ? "−" : ""}Rs ${digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",")}`;
}

/** Year-on-year change as a percentage, or null when either year has no validated value. */
export function change(prev: Fact | undefined, cur: Fact | undefined): number | null {
  if (!prev?.value_pkr || !cur?.value_pkr) return null;
  const a = Number(prev.value_pkr);
  const b = Number(cur.value_pkr);
  if (a === 0) return null;
  return ((b - a) / Math.abs(a)) * 100;
}

export function formatChange(pct: number): string {
  const sign = pct > 0 ? "+" : pct < 0 ? "−" : "";
  return `${sign}${Math.abs(pct).toFixed(1)}%`;
}

/** Why a cell has no value, in the words the table shows. */
export function missingReason(f: Fact | undefined): string {
  if (!f) return "not available";
  switch (f.status) {
    case "needs_review":
      return "pending review";
    case "quarantined":
      return "failed a check";
    case "not_found":
      return f.reason ?? "not found";
    default:
      return "not available";
  }
}

export const STATUS_TEXT: Record<Document["status"], string> = {
  processed: "Read",
  not_available: "Not available",
  download_failed: "Download failed",
  hash_mismatch: "File changed",
};

export function counts() {
  const facts = snapshot.facts;
  const by = (s: FactStatus) => facts.filter((f) => f.status === s).length;
  return {
    target: facts.length,
    validated: by("validated"),
    needsReview: by("needs_review"),
    quarantined: by("quarantined"),
    notFound: by("not_found"),
    reportsRead: snapshot.documents.filter((d) => d.status === "processed").length,
    reportsExpected: snapshot.documents.length,
  };
}
