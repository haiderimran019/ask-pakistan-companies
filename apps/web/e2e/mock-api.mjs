// A stand-in for the FastAPI backend with SYNTHETIC data only (placeholder companies and
// made-up numbers), so the UI tests are deterministic and never show real report figures.
import { createServer } from "node:http";

const PORT = Number(process.env.MOCK_API_PORT ?? 8765);

// One-page 300x300pt PDF, built here so offsets are correct.
function tinyPdf() {
  const objs = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R >>",
  ];
  const stream = "BT /F1 12 Tf 20 250 Td (Synthetic test page) Tj ET";
  objs.push(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`);
  let out = "%PDF-1.4\n";
  const offsets = [];
  objs.forEach((o, i) => {
    offsets.push(out.length);
    out += `${i + 1} 0 obj\n${o}\nendobj\n`;
  });
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  for (const off of offsets) out += `${String(off).padStart(10, "0")} 00000 n \n`;
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, "latin1");
}

const DOC = "00000000-0000-4000-8000-000000000001";
const cite = (id, ticker, page, raw) => ({
  id, kind: "fact", document_id: DOC, page_no: 1, bbox: [40, 60, 160, 80], raw_text: raw,
  label: "Revenue", ticker, fiscal_year: 2026, metric: "revenue", source_url: "https://example.org/report.pdf",
  excerpt: null,
});

const ANSWER = {
  route: "numeric",
  status: "partial",
  text: "Example Cement A had the highest revenue in FY2026, at PKR 1.00 bn [c1].",
  table: {
    columns: [{ key: "revenue:2026", label: "Revenue FY2026" }],
    rows: [
      { ticker: "EXA", company: "Example Cement A", cells: { "revenue:2026": { value_pkr: "1000000000", display: "PKR 1.00 bn", status: "ok", citation_ids: ["c1"] } } },
      { ticker: "EXB", company: "Example Cement B", cells: { "revenue:2026": { value_pkr: null, display: "pending review", status: "not_validated", citation_ids: [] } } },
    ],
  },
  citations: [cite("c1", "EXA", 1, "1,000,000")],
  notes: ["Example Cement B: revenue FY2026 is pending review, so it is left out."],
  plan: { kind: "rank" },
  reason: null,
  latency_ms: 42,
};

const rate = (value, hits, total) => ({ value, hits, total });
const HEALTH = {
  documents: { current: 3, companies: 2, expected: 30 },
  facts: { answerable: 4, total: 6, target: 150 },
  open_failures: [{ stage: "extract", reason_code: "metric_not_found", open: 2 }],
  queries_7d: { count: 5, p50_ms: 120.0, p95_ms: 900.0, cost_usd: "0", refused: 1, errors: 0 },
  evaluation: {
    dev: {
      run_at: "2026-01-01T00:00:00+00:00", git_sha: "abc1234", gold_labelled: 0, gold_target: 90,
      questions: 3, pending_gold: 2, latency_ms: { p50: 100, p95: 200 }, cost_usd: { total: "0", per_question: "0" },
      coverage: rate(0.5, 45, 90), extraction_accuracy: rate(null, 0, 0), citation_correctness: rate(null, 0, 0),
      route_accuracy: rate(1, 3, 3), plan_accuracy: rate(1, 2, 2), answer_accuracy: rate(null, 0, 0),
      refusal_accuracy: rate(1, 1, 1), false_refusal_rate: rate(0, 0, 2),
    },
    heldout: null,
  },
};

createServer((req, res) => {
  const send = (status, body, headers = {}) => {
    res.writeHead(status, { "content-type": "application/json", ...headers });
    res.end(JSON.stringify(body));
  };
  if (req.url === "/api/healthz") return send(200, { status: "ok" });
  if (req.url === "/api/health") return send(200, HEALTH);
  if (req.url?.startsWith("/api/documents/")) {
    res.writeHead(200, { "content-type": "application/pdf" });
    return res.end(tinyPdf());
  }
  if (req.url === "/api/ask" && req.method === "POST") {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const q = JSON.parse(body || "{}").question ?? "";
      if (q.includes("busy")) return send(429, { detail: "Too many questions; please wait a moment." }, { "Retry-After": "7" });
      if (q.includes("broken")) return send(500, { detail: "boom" });
      if (q.includes("advice"))
        return send(200, { ...ANSWER, route: "unanswerable", status: "refused", table: null, citations: [], notes: [],
          text: "I can't give investment advice.", reason: "advice" });
      return send(200, ANSWER);
    });
    return;
  }
  send(404, { detail: "not found" });
}).listen(PORT, "127.0.0.1");
