/**
 * Types and calls for the FastAPI backend. The browser calls same-origin /api/* paths,
 * which next.config.ts rewrites to the API; server components call API_URL directly.
 */

export type Status = "answered" | "partial" | "refused" | "error";
export type Route = "numeric" | "narrative" | "unanswerable" | "rejected";

export interface Citation {
  id: string;
  kind: "fact" | "restated" | "narrative";
  document_id: string | null;
  page_no: number | null;
  bbox: [number, number, number, number] | null;
  raw_text: string | null;
  label: string | null;
  ticker: string | null;
  fiscal_year: number | null;
  metric: string | null;
  source_url: string | null;
  excerpt: string | null;
}

export interface TableCell {
  value_pkr: string | null;
  display: string;
  status: "ok" | "not_extracted" | "not_validated" | "computed";
  citation_ids: string[];
}

export interface Table {
  columns: { key: string; label: string }[];
  rows: { ticker: string; company: string; cells: Record<string, TableCell> }[];
}

export interface Answer {
  route: Route;
  status: Status;
  text: string;
  table: Table | null;
  citations: Citation[];
  notes: string[];
  plan: Record<string, unknown> | null;
  reason: string | null;
  latency_ms: number;
}

export type AskResult =
  | { kind: "answer"; answer: Answer }
  | { kind: "rate_limited"; retryAfterSeconds: number; message: string }
  | { kind: "rejected"; message: string }
  | { kind: "failed"; message: string };

export const MAX_QUESTION_CHARS = 500;

async function detail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    return typeof body.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

export async function ask(question: string, signal?: AbortSignal): Promise<AskResult> {
  let res: Response;
  try {
    res = await fetch("/api/ask", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question }),
      signal,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    return { kind: "failed", message: "Couldn't reach the server. Check your connection and try again." };
  }
  if (res.ok) {
    try {
      const body: unknown = await res.json();
      if (isAnswer(body)) return { kind: "answer", answer: body };
      return { kind: "failed", message: "The server sent an answer that couldn't be read. Please try again." };
    } catch {
      return { kind: "failed", message: "The server sent an answer that couldn't be read. Please try again." };
    }
  }
  if (res.status === 429) {
    const retry = Number(res.headers.get("Retry-After") ?? "10");
    return {
      kind: "rate_limited",
      retryAfterSeconds: Number.isFinite(retry) && retry > 0 ? retry : 10,
      message: await detail(res, "Too many questions; please wait a moment."),
    };
  }
  if (res.status === 422) {
    return { kind: "rejected", message: await detail(res, "That question can't be accepted.") };
  }
  if (res.status === 504) {
    return { kind: "failed", message: await detail(res, "The question took too long to answer.") };
  }
  return { kind: "failed", message: "Something went wrong answering this question. Please try again." };
}

/** The fields the page reads unguarded; anything else is treated as a failed answer. */
function isAnswer(x: unknown): x is Answer {
  if (typeof x !== "object" || x === null) return false;
  const a = x as Record<string, unknown>;
  return (
    typeof a.text === "string" &&
    typeof a.status === "string" &&
    Array.isArray(a.citations) &&
    Array.isArray(a.notes) &&
    (a.table === null || a.table === undefined || (typeof a.table === "object" && Array.isArray((a.table as Record<string, unknown>).rows)))
  );
}

/** Ticker to company name, for naming citations when an answer has no table. */
export async function companyNames(): Promise<Record<string, string>> {
  try {
    const res = await fetch("/api/companies");
    if (!res.ok) return {};
    const rows = (await res.json()) as { ticker: string; legal_name: string }[];
    return Object.fromEntries(rows.map((r) => [r.ticker, r.legal_name]));
  } catch {
    return {};
  }
}

export function pdfUrl(documentId: string): string {
  return `/api/documents/${encodeURIComponent(documentId)}/pdf`;
}

export interface Rate {
  value: number | null;
  hits: number | null;
  total: number | null;
}

export interface EvaluationSummary {
  run_at: string | null;
  git_sha: string | null;
  gold_labelled: number | null;
  gold_target: number | null;
  questions: number | null;
  pending_gold: number | null;
  latency_ms: { p50: number | null; p95: number | null } | null;
  cost_usd: { total: string; per_question: string } | null;
  coverage: Rate;
  extraction_accuracy: Rate;
  citation_correctness: Rate;
  route_accuracy: Rate;
  plan_accuracy: Rate;
  answer_accuracy: Rate;
  refusal_accuracy: Rate;
  false_refusal_rate: Rate;
}

export interface Health {
  documents: { current: number; companies: number; expected: number };
  facts: { answerable: number; total: number; target: number };
  open_failures: { stage: string; reason_code: string; open: number }[];
  queries_7d: {
    count: number;
    p50_ms: number | null;
    p95_ms: number | null;
    cost_usd: string;
    refused: number;
    errors: number;
  };
  evaluation: { dev: EvaluationSummary | null; heldout: EvaluationSummary | null };
}

/** Server-side only: the API's own base URL (never exposed to the browser). */
export function apiBase(): string {
  return process.env.API_URL ?? "http://127.0.0.1:8000";
}
