"use client";

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { CitationButton } from "@/components/CitationButton";
import { CitedText } from "@/components/CitedText";
import { DataTable } from "@/components/DataTable";
import { SourceViewer } from "@/components/SourceViewer";
import { StatusLabel } from "@/components/StatusLabel";
import { type Answer, type Citation, MAX_QUESTION_CHARS, ask, companyNames } from "@/lib/api";
import styles from "./Ask.module.css";

const EXAMPLES = [
  "Which companies increased profit but also took on more debt?",
  "Which company had the highest revenue in FY2026?",
  "How did Kohat Cement's total debt change from FY2024 to FY2026?",
  "What did Maple Leaf Cement's directors say about energy costs?",
];

type State =
  | { kind: "idle" }
  | { kind: "loading"; question: string }
  | { kind: "answer"; question: string; answer: Answer }
  | { kind: "failed"; question: string; message: string }
  | { kind: "rejected"; question: string; message: string }
  | { kind: "rate_limited"; question: string; message: string; until: number; seconds: number };

const WIDE = "(min-width: 64rem)";

function useWide(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const mq = window.matchMedia(WIDE);
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => window.matchMedia(WIDE).matches,
    () => true,
  );
}

function useSecondsLeft(until: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!until) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [until]);
  return until ? Math.max(0, Math.ceil((until - now) / 1000)) : 0;
}

export function Ask() {
  const [question, setQuestion] = useState("");
  const [state, setState] = useState<State>({ kind: "idle" });
  const [open, setOpen] = useState<Citation | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const inflight = useRef<AbortController | null>(null);
  const wide = useWide();
  const waitSeconds = useSecondsLeft(state.kind === "rate_limited" ? state.until : null);
  const [known, setKnown] = useState<Record<string, string>>({});
  useEffect(() => {
    let live = true;
    void companyNames().then((n) => live && setKnown(n));
    return () => {
      live = false;
    };
  }, []);

  const submit = useCallback(async (q: string) => {
    const text = q.trim();
    if (!text) return;
    inflight.current?.abort();
    const ctrl = new AbortController();
    inflight.current = ctrl;
    setOpen(null);
    setState({ kind: "loading", question: text });
    try {
      const r = await ask(text, ctrl.signal);
      if (r.kind === "answer") setState({ kind: "answer", question: text, answer: r.answer });
      else if (r.kind === "rate_limited")
        setState({
          kind: "rate_limited",
          question: text,
          message: r.message,
          until: Date.now() + r.retryAfterSeconds * 1000,
          seconds: r.retryAfterSeconds,
        });
      else setState({ kind: r.kind, question: text, message: r.message });
    } catch {
      /* aborted by a newer question */
    }
  }, []);

  const answer = state.kind === "answer" ? state.answer : null;
  const citations = useMemo(
    () => Object.fromEntries((answer?.citations ?? []).map((c) => [c.id, c])),
    [answer],
  );
  const names = useMemo(
    () => ({ ...known, ...Object.fromEntries((answer?.table?.rows ?? []).map((r) => [r.ticker, r.company])) }),
    [answer, known],
  );

  const openCitation = useCallback((c: Citation, el: HTMLButtonElement) => {
    opener.current = el;
    setOpen(c);
  }, []);
  const closeViewer = useCallback(() => {
    // Commit the close first: until the modal dialog is gone, the rest of the page is inert.
    flushSync(() => setOpen(null));
    opener.current?.focus();
  }, []);

  const pending = state.kind === "loading";
  const blocked = waitSeconds > 0;
  const remaining = MAX_QUESTION_CHARS - question.length;

  return (
    <div className={open && wide ? styles.withViewer : undefined}>
      <div className={styles.column}>
        <form
          role="search"
          aria-label="Ask a question"
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            if (!pending && !blocked) void submit(question);
          }}
        >
          <label htmlFor="question" className={styles.label}>
            Your question
          </label>
          <textarea
            id="question"
            ref={field}
            className={styles.field}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                e.currentTarget.form?.requestSubmit();
              }
            }}
            required
            maxLength={MAX_QUESTION_CHARS}
            rows={3}
            aria-describedby="question-help question-count"
            placeholder="e.g. Which companies increased profit but also took on more debt?"
          />
          <div className={styles.formFoot}>
            <div>
              <p id="question-help" className="muted">
                Press Enter to ask, Shift+Enter for a new line.
              </p>
              <p id="question-count" className="muted">
                {remaining} of {MAX_QUESTION_CHARS} characters left.
              </p>
            </div>
            <button
              type="submit"
              className={styles.submit}
              disabled={pending || blocked || question.trim().length === 0}
            >
              {pending ? "Asking…" : blocked ? `Wait ${waitSeconds}s` : "Ask"}
            </button>
          </div>
        </form>

        <p className="visually-hidden" aria-live="polite">
          {pending ? "Checking validated figures." : answer ? "Answer ready." : ""}
        </p>
        <section className={styles.result} aria-labelledby="result-title" aria-busy={pending}>
          <h2 id="result-title" className={state.kind === "idle" ? "visually-hidden" : undefined}>
            Answer
          </h2>

          {state.kind === "idle" && (
            <div className={styles.empty}>
              <h3>Try one of these</h3>
              <ul className={styles.examples}>
                {EXAMPLES.map((ex) => (
                  <li key={ex}>
                    <button
                      type="button"
                      className={styles.example}
                      onClick={() => {
                        setQuestion(ex);
                        void submit(ex);
                      }}
                    >
                      {ex}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {state.kind !== "idle" && <p className={styles.asked}>&ldquo;{state.question}&rdquo;</p>}

          {pending && (
            <div>
              <p className="muted">Checking validated figures…</p>
              <div className={styles.skeleton} aria-hidden="true">
                <span />
                <span />
                <span />
              </div>
            </div>
          )}

          {(state.kind === "failed" || state.kind === "rejected" || state.kind === "rate_limited") && (
            <div role="alert" className={styles.problem}>
              <p>
                {state.message}
                {state.kind === "rate_limited" && ` You can ask again in ${state.seconds} seconds.`}
              </p>
              {state.kind === "failed" && (
                <button type="button" className="button-secondary" onClick={() => void submit(state.question)}>
                  Retry
                </button>
              )}
              {state.kind === "rejected" && (
                <button type="button" className="button-secondary" onClick={() => field.current?.focus()}>
                  Edit the question
                </button>
              )}
            </div>
          )}

          {answer && (
            <div>
              <p className={styles.meta}>
                <StatusLabel status={answer.status} />
                <span className="muted">
                  {answer.route === "narrative" ? "From report text" : answer.route === "numeric" ? "From validated figures" : ""}
                  {answer.latency_ms ? ` · ${(answer.latency_ms / 1000).toFixed(1)} s` : ""}
                </span>
              </p>
              <p className={styles.text}>
                <CitedText text={answer.text} citations={citations} names={names} activeId={open?.id ?? null} onOpen={openCitation} />
              </p>
              {answer.table && answer.table.rows.length > 0 && (
                <DataTable
                  table={answer.table}
                  caption="Figures behind the answer"
                  citations={citations}
                  names={names}
                  activeId={open?.id ?? null}
                  onOpen={openCitation}
                />
              )}
              {answer.notes.length > 0 && (
                <>
                  <h3>Notes</h3>
                  <ul className={styles.notes}>
                    {answer.notes.map((n) => (
                      <li key={n}>
                        <CitedText text={n} citations={citations} names={names} activeId={open?.id ?? null} onOpen={openCitation} />
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {answer.citations.length > 0 && (
                <>
                  <h3>Sources</h3>
                  <ol className={styles.sources}>
                    {answer.citations.map((c) => (
                      <li key={c.id}>
                        <CitationButton
                          variant="full"
                          citation={c}
                          id={c.id}
                          names={names}
                          active={open?.id === c.id}
                          onOpen={openCitation}
                        />
                      </li>
                    ))}
                  </ol>
                </>
              )}
            </div>
          )}
        </section>
      </div>
      {open && <SourceViewer citation={open} names={names} inline={wide} onClose={closeViewer} />}
    </div>
  );
}
